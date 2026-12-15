# M3 + M7: Pixels to floor, and one visitor across cameras

> Phases 3 and 7 of [ROADMAP.md](../ROADMAP.md). Builds on M2 (pipeline), M4 (30 cameras on an L4) and M6/M9 (supervisor, dashboard).
> Result: every camera's people land on **one floor plan in metres** (7–12 cm median error with accurate boxes),
> and a matcher turns "a person on four cameras" into **one visitor**, across overlapping views and across gaps.
> On WILDTRACK (7 overlapping cameras, 298 people in the scored area over 200 s):
> - with accurate boxes and our own tracker, adding up the cameras says **1,725**; the matcher says **272** (−9%), IDF1 **0.94**;
> - with the real pipeline (YOLO11n at 640 + our tracker, at the dataset's 2 fps), the cameras say **1,067**; the matcher says **347** (+16%), IDF1 0.65.
>   The remaining error is detection and tracking, measured and explained below, not the matching.
>
> The same matcher runs live as one supervised process. On real RTSP video of the 7 cameras its per-minute counts are
> within 5% of the offline run; 28 cameras cost about 12% of one CPU core.
> Every step: what, why, how, what we saw. Modal cost: **$0** (all on the Mac).

---

## 0. Why this milestone

The JD says: *"Make someone seen by two cameras count as one visitor, across overlapping views and across the gaps between cameras."*

Until now every camera counted on its own. In a mall, a person walking down a corridor is seen by 2–5 cameras, so adding up the cameras counts them 2–5 times. On WILDTRACK, where seven cameras watch one square, the average person is on **4.3 cameras at once**. A footfall number that is 4× too high is worse than no number.

Two things blocked this:
1. **Our rig can't test it.** It replays unrelated clips, so no person ever appears on two cameras. We need real footage where the same person carries the same ID on every camera.
2. **"Same place, same time" needs a shared place.** Pixels on camera 3 and pixels on camera 5 can't be compared, but metres on one floor plan can. That's M3, so it comes first.

---

## Step 1: Pixels to floor (`pipeline/floor.py`), the core of M3

**What:** one 3×3 homography per camera, mapping image pixels to floor-plan metres.

**Why a homography works:** people stand on the floor, and the floor is a plane. A pinhole camera maps any plane to the image by a 3×3 matrix, so the point where a person touches the floor maps back to metres exactly.

**Why the feet and not the box centre:** the formula is only true for points *on* the floor. A box centre is about 0.9 m up; projected as if it were on the floor, it lands metres too far away (further the more the camera looks sideways). We use the bottom-centre of the box, the same point `pipeline/analytics.py` already uses for line counting.

**Two ways to get H, stored the same way** (one JSON file per site, `FloorMap.save/load`, so the pipeline doesn't care which):
- **From a full calibration**, as WILDTRACK gives it (K, R, t): for the floor plane z = 0, `image ~ K [r1 r2 t] (x, y, 1)`, so `H = inv(K [r1 r2 t])`. Watch the units: WILDTRACK's world is in centimetres.
- **From 4+ clicked points** (`FloorMap.from_points`, `cv2.findHomography`): point at a floor tile corner in the image, type its position from the floor plan. This is what a real building gets at install time, in minutes per camera.

**Three details that bit:**
- **The sign of w.** H and −H are the same homography, but the sign of the third coordinate tells "in front of the camera" from "behind it". A pixel above the horizon "hits the floor" behind the camera and would give a confident, wrong position. We fix the sign with the bottom-centre pixel (on a CCTV camera it always looks at the floor), then return NaN for anything with w ≤ 0.
- **Sub stream vs main stream.** A camera calibrated on its 1080p main stream and read on its 640×360 sub stream has the same view, only scaled. `to_floor(cam, pts, frame_wh)` rescales, so one calibration serves both.
- **Coverage needs a distance limit.** `coverage(cam)` says which floor cells a camera sees, which drives the overlap graph. "Lands inside the image" alone said cameras 100 m apart overlap: floor far beyond the site projects just above the horizon of every camera. A cell now also needs at least 7 pixels per metre there, which is where the farthest 1% of WILDTRACK's annotated people stand. Floor 100 m away is under 1 px/m.

**Check (M3 "Done when"):** project the feet of every ground-truth box and compare with the annotated floor position.

| camera | samples | median error | p90 |
|---|---|---|---|
| C1 | 8,453 | 11.8 cm | 19.3 cm |
| C2 | 3,496 | 7.6 cm | 14.6 cm |
| C3 | 6,278 | 8.8 cm | 18.1 cm |
| C4 | 2,024 | 8.9 cm | 19.0 cm |
| C5 | 3,886 | 7.2 cm | 10.0 cm |
| C6 | 9,379 | 10.2 cm | 25.8 cm |
| C7 | 3,604 | 7.5 cm | 25.4 cm |

Tens of centimetres, not metres: calibration and units are right. (If you see metres, suspect cm vs m, or the box centre instead of the feet.)
With **YOLO's** boxes instead of the annotated ones, the median is 19–40 cm per camera, but the p90 is 0.4–1.7 m
(`results/m7-wildtrack/RESULTS.md`). That is the number that matters live: it sets how close two cameras' points must be
to count as "the same place".

**Where the big errors come from (a wrong guess, then the measurement).** The first guess was occlusion: legs hidden, box
ends at the knees, "feet" too high. Wrong: boxes with > 1 m error end only ~5 px from the annotated bottom. The cause is
**distance**. Far from a camera the floor is foreshortened along the viewing direction, so 5 px can be a metre:

| pixels per metre at that spot (worst direction) | share of views | median error | p90 |
|---|---|---|---|
| < 10 | 17% | 40 cm | ~3 m |
| 10–20 | 25% | 31 cm | 1.7 m |
| 20–40 | 32% | 24 cm | 1.0 m |
| > 40 | 26% | 18–23 cm | 0.4–0.5 m |

So every floor point can carry its own uncertainty, `FloorMap.sigma()`: ~6 px of box jitter divided by the local
pixels-per-metre, plus 15 cm. Workers can send it with each point. (Used to weight views in fusion, it did *not* beat
the plain average on WILDTRACK, so it is available but off by default; Step 5.)

Boxes cut by the bottom of the image have no feet in view, and their "feet" are wherever the image ends. They are dropped from matching (`EDGE = 3` px). About 3% of WILDTRACK's boxes reach past the bottom edge.

![floor coverage](../results/m7-wildtrack/coverage.png)

---

## Step 2: Real multi-camera footage (`eval/wildtrack.py`)

**Why WILDTRACK:** 7 cameras that overlap heavily, joint calibration, and **person IDs shared across cameras**, which is what scoring de-duplication needs. 400 synchronised frames per camera (2 fps over 200 s, 1080p, already undistorted), 313 people in the 12 m × 36 m annotated area. It is research-use data: frames and annotations stay in `data/` (gitignored); only our metrics and floor plots are committed.

**What we learned from the ground truth before writing any matching:**
- 24.8 people on the floor per frame, walking at 0.9 m/s median (1.6 m/s p90).
- **Each person is on 4.3 cameras at a time** (every annotated person is on at least 2). So the naive sum should be about 4–5× too high, and it is.

**Downloading it:** the archive is 6.8 GB. Two things went wrong, both worth knowing for any big dataset pull (WHAT_BROKE #42–43): curl sat on a stalled connection for 15 minutes with no error (`--retry` only covers failures, not a silent stall; `--speed-limit/--speed-time` does), and the zip, made with macOS's archiver, stores offsets past 4 GB wrongly, so reading single files out of it by byte range needed a fix. Annotations and calibration were pulled first (a few MB, by HTTP range requests), so everything except the detector could be built before the images arrived.

---

## Step 3: Three input levels, to tell where errors come from

A wrong count can come from the detector, the per-camera tracker or the cross-camera matcher. Testing only the full pipeline can't tell you which. So every experiment runs at three levels:

| level | boxes | per-camera IDs | what can go wrong |
|---|---|---|---|
| **oracle** | annotated | annotated | only the cross-camera step |
| **gtbox** | annotated | our ByteTrack | + tracking (ID switches, broken tracks) |
| **yolo** | YOLO11n | our ByteTrack | + detection: the real pipeline |

The tracker is the live one: `make_tracker(fps)` was pulled out of `CameraAnalytics`, so evaluation and production can't drift apart.

---

## Step 4: First design: join whole per-camera tracks (`CrossCamMatcher`)

**The idea ("track first, then match"):** workers already track each camera. The matcher only joins their tracks:
- every 0.5 s step, for each pair of cameras that share floor, a **Hungarian assignment** pairs their floor points (nothing further apart than 1 m). Each pairing is a vote "track A on camera 1 is track B on camera 2". Hungarian, not nearest neighbour, because in a group one person would otherwise "match" two people standing together;
- two tracks join (union-find) after enough votes and enough agreement;
- **cannot-link:** two tracks from the same camera alive at the same time are two people; two groups that were clearly apart (> 2 m) more often than together are not joined.

**What we saw:**
- **Oracle:** 284 counted for 313 people, IDF1 0.97. The joining logic works.
- **Our tracker: 532 (+70%), IDF1 0.61.** Joining fell apart.

**Diagnosis, in two steps:**
1. **Pieces too short to vote.** At 2 fps, ByteTrack breaks a person into pieces of median length 3 frames. A 3-frame piece can collect at most 3 votes. Fix: votes are pooled per *group*, and a stitch step re-joins a track that ended with one that started within 2 s where it was heading. Better, but still poor.
2. **Tracks that switch people.** Matching our track IDs to the annotated boxes: **51% of tracks switch from one person to another at some point**, and 20% of all points sit on the wrong person. One switched track welds two people into one group, and the cannot-link rules then keep both people's other views out. Tuning ByteTrack didn't fix it: a 2 s lost-track buffer cut the number of pieces but made switches *worse* (59%).

**Lesson:** a design that trusts per-camera IDs is only as good as the worst tracker in the building. At 2 fps in a crowd, that is bad. Live at 5 fps it is better, but occlusions and crossings cause the same switches.

---

## Step 5: Second design: fuse, then track (`FloorTracker`, the one used live)

**The idea:** per-camera track IDs become *hints*, not truth.
1. **Fuse:** every step, cluster all cameras' floor points into people: at most one point per camera, everyone in a cluster within 1.5 m of each other (complete linkage), cheapest pairs first. Two points whose local tracks were in the same global track a moment ago are cheaper to pair; in different global tracks, dearer.
2. **Track on the floor:** assign clusters to global tracks (Hungarian on distance to each track's predicted position, again with a bonus for matching hints). Leftover clusters start tentative tracks, confirmed on a second hit. A track unseen for 3 s ends; the stitch step re-joins broken ones (within 4 s and 1.5 m).

A person on four cameras becomes one point averaged over four views, which is also more accurate than any single view.

**First result, annotated boxes + our tracker (whole area, 1 m gate):** v2 counted 302 for 313 people (IDF1 0.93, MODA 0.97) where v1 counted 532. It costs 2–7 ms per step for 7 cameras.

**Then the real detector, and two more things to fix:**
1. **Phantoms at the edge of the scored area.** With YOLO, 28.5% of detections inside the area matched no annotated person, 2–5 m from anyone annotated. Drawing them on a frame showed why: they are people standing just *outside* the annotated grid, seen by a camera that has a metre of floor error there, so they project inside. The annotators were right not to label them. Scoring now uses the area shrunk by 1 m on every side, for ground truth and predictions alike (the matcher still sees everything).
2. **Noisy positions break floor tracks.** Even keeping only YOLO boxes that match an annotated person, the count stayed far too high while the people-per-frame was right: the global tracks kept breaking and restarting under YOLO's position noise. A sweep on the first 100 s (`gate`, `end_after`, `stitch`) showed the same trade-off as the gap gate below: looser settings fix the count and cost identity. The chosen setting (1.5 m gate, 3 s, stitch 4 s / 1.5 m) is within 0.01 IDF1 of the best on every input level and cuts the YOLO-640 count error from +49% to +16%. Its price: with accurate boxes it now slightly *under*-counts (−9%), because a 1.5 m gate merges some people walking close together. A deployment would set this per site from a short labelled sample.

Weighting views by their uncertainty (`sigma`, Step 1) was tried here too: it moved counts both ways and lowered IDF1 with accurate boxes (0.928 → 0.891), so it is off by default.

**Final results (scored area, full 200 s; `results/m7-wildtrack/RESULTS.md`):**

| input | matcher | real people | sum of per-camera tracks | counted | error | IDF1 | MODA |
|---|---|---|---|---|---|---|---|
| oracle | v1 join tracks | 298 | 1,319 | 270 | −9% | 0.969 | 0.976 |
| oracle | **v2 fuse, then track** | 298 | 1,319 | **268** | −10% | 0.952 | 0.987 |
| gtbox | v1 join tracks | 298 | 1,725 | 488 | +64% | 0.595 | 0.177 |
| gtbox | **v2 fuse, then track** | 298 | 1,725 | **272** | −9% | **0.939** | **0.971** |
| YOLO11n 640 | v1 join tracks | 298 | 1,067 | 350 | +17% | 0.530 | −0.073 |
| YOLO11n 640 | **v2 fuse, then track** | 298 | 1,067 | **347** | +16% | **0.650** | **0.440** |
| YOLO11n 1280 | **v2 fuse, then track** | 298 | 1,498 | 475 | +59% | 0.693 | 0.345 |

How to read it:
- **The matcher is right when its inputs are:** IDF1 0.94–0.95 with accurate boxes, whatever the per-camera IDs.
- **The naive sum is 3.6–5.8× too high** at every level; de-duplication brings the real pipeline to +16%.
- **The real pipeline's remaining error is detection and tracking at 2 fps**: imprecise far-away feet, and fragments. YOLO at 1280 finds more far and small people (per-camera sum 1,498 vs 1,067), but those are exactly the imprecise views, so it counts *worse* after matching. Next: the live 5 fps, a larger detector, and per-site tuning.
- The second half alone (t ≥ 100 s, never used for tuning) gives the same picture: YOLO 640 counts 160 for 139, IDF1 0.73.

![global tracks](../results/m7-wildtrack/global_tracks.png)

Thirty seconds of the floor (annotated boxes + our tracker): one colour per global ID, a dot where each was last seen. Most people cross the square diagonally; the few short clusters are people standing still.

![occupancy heatmap](../results/m7-wildtrack/heatmap.png)

The M3 floor-plan heatmap from the real pipeline (YOLO 640, all cameras fused). The bright cells are people who stood in one place for minutes; the walkways show as the faint diagonal band.

---

## Step 6: Gaps between cameras

**The problem:** in a building, cameras often don't overlap. A person leaves camera A's view, walks 5 m unseen, and appears on camera B. Place and time can't prove they are the same person, because nobody saw the walk.

**Faking gaps on WILDTRACK, with ground truth intact:** the floor is cut into 6 m strips with 3 m empty bands between them, and each strip is given to the camera that sees most of it (C3, C6, C1, C2). Each camera "sees" only its strip: detections outside it are dropped *before* tracking, as if the camera's view ended there. People crossing a band vanish and reappear on the next camera, and the annotations still say who they were.

One fairness rule: C2 sees only 39% of its strip. People standing in its blind spot are a *coverage* problem, not a matching error, so ground truth counts a person only where the strip's camera could see them.

**Matching across a gap** (`CrossCamMatcher._match_gaps`, inherited by `FloorTracker`):
- a **topology** says which strip leads to which (here from geometry; in a building, a small config file from the floor plan: "exit 3 of camera 12 leads to camera 14");
- a **transit window** (12 s) limits how long the walk can take;
- the reappearance must be near where the person was heading (their exit velocity × time unseen, with an allowance that grows with time unseen);
- **appearance (ReID):** an OSNet embedding from the **3 best crops per track** (tall, confident, not overlapping anyone, not cut by the image edge), computed when the track ends;
- one Hungarian assignment per batch of ended tracks, so two people can't claim the same successor.

**When is a global ID final?** Only once the transit window has closed. A minute's unique-visitor count therefore waits lateness (1 s) + track end (3 s) + transit window (12 s) before it's written. That delay is the watermark the 15-minute report needs (M8).

**Count right for the wrong reasons.** Tuning the place-and-time gate on the first 100 s, the tightest gate (1 m) gave exactly the right count, 191 for 191, but a *worse* IDF1 than a 2 m gate. Wrong joins and missed joins cancelled out. **Tune and judge on identity (IDF1), not on the count alone.**

| input | gap matching | real people | per-camera sum | counted | IDF1 |
|---|---|---|---|---|---|
| oracle | place + time | 279 | 436 | 261 | 0.873 |
| oracle | + ReID | 279 | 436 | 268 | 0.871 |
| gtbox | place + time | 279 | 421 | 252 | 0.807 |
| gtbox | + ReID | 279 | 421 | 260 | 0.806 |
| YOLO11n 1280 | place + time | 279 | 413 | 251 | 0.507 |
| YOLO11n 1280 | + ReID | 279 | 413 | 261 | 0.508 |

**ReID helped less than expected, and the reason was measured.** With annotated identities, OSNet's cosine distance between two tracks of the *same* person on different cameras has a median of 0.38; between *different* people, 0.58. The two distributions overlap (same-person p90 0.54 vs different-people p10 0.46), and a track's closest match on another camera is the right person 60% of the time. Off the shelf, on 1080p outdoor footage with people 50–300 px tall, appearance is a tie-breaker, not a decider. Here place and time already narrow each gap to a few candidates, so ReID only changes ~10 joins out of hundreds. The cap on ReID distance (0.5) was tuned on the first 100 s. Next: fine-tune on a site's own footage (self-supervised from overlap tracks, which give free same-person pairs), and better crops (higher resolution main stream for the crops only).

YOLO at 640 is worse here (IDF1 0.44): when each strip has only one camera, every missed detection is a gap in the track; there is no second view to fill it.

**ReID cost:** 9.3 ms per crop on the Mac's GPU (batches of 64), 3 crops per track. A busy entrance camera sees maybe 2,000 tracks an hour: 6,000 crops, about **56 s of GPU per camera-hour** (~1.6% of one GPU). Per frame it would be thousands of times more.

![gap zones](../results/m7-wildtrack/zones.png)

---

## Step 7: Scoring: why IDF1, and why not only counts

- **Counts** (real people vs counted) are what the client sees, but as the gap tuning showed, they can be right for the wrong reasons.
- **IDF1** (Ristani et al., 2016) asks: over all frames, how often does the system's identity for a person stay the same one? Computed on the floor: predicted people are matched to annotated people within 1 m, then a one-to-one map of identities maximises agreement (`scipy.optimize.linear_sum_assignment`). It punishes both merging two people and splitting one.
- **MODA** (0.5 m) checks detection: missed people and phantom people per frame. A low MODA with a good count means duplicates at the same moment.
- **HOTA** is skipped: it needs the TrackEval toolkit and its data format, and IDF1 already answers the question here ("is this one person, all the way?").
- Thresholds were chosen on the first 100 s; `results.json` has every row for t ≥ 100 s too.

---

## Step 8: Live: the same matcher, in real time (`pipeline/matcher.py`)

```
worker (per camera group) --UDP 127.0.0.1:9150--> matcher --> counts.db `visitors` (one row per closed minute)
  tracks -> feet -> floor metres                            --> Prometheus + Grafana row "People, counted once"
```
- **Workers** (`--floor-calib site.json`) send floor points, one per track per 0.5 s step (aligned to the matcher's steps), with track IDs made unique per worker process (`w0.<pid>.<id>`, because IDs restart when a worker restarts). With `--reid`, each worker keeps the 3 best crops per live track (resized to 128×256, so memory stays small) and sends one embedding when the track ends.
- **UDP on localhost, on purpose:** a worker must never block or crash because the matcher is slow or restarting. A datagram nobody reads is dropped, and the cameras keep being counted on their own.
- **The matcher** bins points into 0.5 s steps and matches a step once it is 1 s old (workers run at slightly different lags). It writes each minute once that minute is past the watermark, and forgets groups finished more than 2 minutes before (`prune`): its memory stays flat over 100 minutes of data (1.5–1.7 MB of Python heap).
- **Supervised like a worker:** with `--floor-calib`, the supervisor runs it as one more worker with the same restart, hang (heartbeat from its receive loop) and memory rules. Its metrics port follows the workers' (9100 + n), so Prometheus already scrapes it.

**Checked end to end** (`eval/live_feed_test.py`): the real matcher process, fed WILDTRACK's tracks over UDP in real time, as 4 copies of the 7 cameras (28 cameras, 100 m apart so copies can't match):

| minute | live unique visitors | offline, same minutes (×4) | per-camera sum (live) |
|---|---|---|---|
| 1 (partial) | 216 | 216 | 964 |
| 2 | 396 | 396 | 2,632 |
| 3 | 492 | 492 | 3,120 |
| 4 (partial) | 292 | 292 | 1,872 |

0 points arrived late. 143,208 floor points in 261 s cost **30 s of CPU: about 12% of one core for 28 cameras** (measured while other work was running on the same Mac; 8% with the earlier 1 m gate). Cross-camera matching is not where a 30-camera box spends its compute.

**Then with real video through the rig.** `eval/wildtrack_replay.sh build` turns each camera's frames into a 10 fps H.264 file; `publish` sends all 7 from **one** ffmpeg, so they stay in step (seven publishers start a fraction of a second apart, which at walking speed is already tens of centimetres of fake disagreement). The supervised pipeline (2 workers + the matcher) ran on those RTSP streams:
```bash
python -m pipeline.run --mode supervised --cams 7 --workers 2 --detect-fps 2 --imgsz 640 \
  --floor-calib data/wildtrack/site.json --duration 0 --run-dir runs/m7-live   # then: eval/wildtrack_replay.sh publish
```

| minute (dataset seconds) | live unique | offline (PNG frames) | ground truth | live per-camera sum |
|---|---|---|---|---|
| 0–33 (partial) | 68 | 89 | 79 | 168 |
| 33–93 | 158 | 167 | 129 | 477 |
| 93–153 | 146 | 139 | 119 | 427 |
| 153–200 | 87 | 85 | 57 | 275 |

Live and offline agree within 5% on full minutes (the first, partial minute is lower live because the readers connected a few seconds after publishing began). 23,320 floor points, 0 late, matcher lag 1.8 s. Against ground truth these per-minute counts are 13–50% high: this is the whole annotated area (no 1 m scoring margin live) and the YOLO-level error above.

---

## Step 9: What's real time and what waits

| | when | why |
|---|---|---|
| per-camera tracking | every frame, in the worker | needs pixels |
| floor point → matcher | ≤ 2 Hz per track | the matcher works in 0.5 s steps |
| overlap fusion | 1 s after the moment (lateness) | workers' lags differ by up to ~1 s |
| stitch | 4 s after a track ends | to see if it reappears |
| gap join (ReID) | when the transit window closes (12 s) | the successor might not have appeared yet |
| minute row written | 16 s after the minute ends | everything above, for every person in it |
| 15-min report | after the last minute is written | M8: publish, then re-publish if late joins change it |

---

## Exercises (interview material)

1. A camera is moved 10° by a cleaner. What happens to the counts? How would you detect it from the data alone? (Hint: its points stop agreeing with its neighbours': the fusion step's per-camera residual grows.)
2. Why does averaging four views beat the best single view? When does it not (one camera badly calibrated)?
3. The client asks for "unique visitors per day". Which parts of this design break over a day, and what would you need (long-term ReID, privacy)?
4. Why is UDP the right transport here, and when would it be wrong?
5. Explain to a building manager, in two sentences, why the camera sum was 1,725 and the real number was 298.
6. YOLO at 1280 found more people per camera but counted worse after matching. Why, and what would you change?

## Done when
- [x] Pixel → floor error per camera in cm (median 7–12 cm with annotated boxes).
- [x] Floor plan with camera coverage, occupancy heatmap and global tracks.
- [x] Table on WILDTRACK: sum of per-camera counts vs de-duplicated count vs ground truth, plus IDF1 and MODA, at three input levels.
- [x] Gaps between cameras: topology + transit window + ReID on a few crops per track, measured.
- [x] The same matcher live, supervised, on the dashboard, checked against the offline result (UDP replay: identical; real RTSP video: within 5%), with its CPU cost at 28 cameras (~12% of one core).
- [ ] The real pipeline within ±10% of ground truth (now +16% at 2 fps): live 5 fps, a larger detector, per-site tuning.
- [ ] Indoor multi-camera data (MMPTrack, by request) and a real building's clicked-point calibration.
