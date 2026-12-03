# Quality test: scaler and source encode

Two things were tested on this laptop:

1. **Scaling filter**: bilinear vs bicubic vs Lanczos when a 1080p slide is
   downscaled to the 540p Low profile.
2. **Browser source ceiling**: the default WHIP sender vs ClassroomCast's
   `contentHint = "text"`, `maintain-resolution`, 6 Mbps sender settings.

Both tests are reproducible; commands are at the bottom.

## 1. Scaler test (SSIM/PSNR)

Source: synthetic 1080p slide with small text and a figure label, 10 s at 30 fps.
Output: 960x540 at 1.2 Mbps, x264 veryfast, no B-frames (Low profile).
Reference: the same slide downscaled with Lanczos, lossless FFV1.

| Scaler | SSIM (All) | PSNR (avg) | Encode wall | CPU |
|---|---:|---:|---:|---:|
| bilinear | 0.997129 | 38.50 dB | 2.30 s | 252% |
| bicubic | 0.999410 | 48.85 dB | 2.35 s | 264% |
| **Lanczos** | **0.999679** | **55.42 dB** | **2.22 s** | **292%** |

![Text comparison](../benchmarks/quality/text-zoom.png)

The zoomed "Exam tip" line shows the practical difference: bilinear softens the
small text, bicubic is close, Lanczos is sharpest. The whole-frame SSIM
understates it because most of the frame is flat colour; the text region is
where a student notices it.

Lanczos is now the default (`stream.scaler = "lanczos"`) for both the screen and
the camera PiP. In this test it used ~16% more CPU than bilinear (292% vs 252%)
with essentially the same wall time.

## 2. Browser source ceiling

A high-motion 720p canvas with text was published over WHIP twice: once with
the browser defaults, once with the settings used by the teacher page. The
browser's own sender stats and MediaMTX ingress counters agree:

| Setting | Browser sender | MediaMTX ingress | Target | Limitation |
|---|---:|---:|---:|---|
| default | 0.57 Mbps | 0.62 Mbps | 0.60 Mbps | bandwidth |
| `contentHint=text`, 6 Mbps, maintain-resolution | 3.39 Mbps | 3.47 Mbps | 6.00 Mbps | none |

A second run measured 3.94 / 4.02 Mbps. The exact value depends on content and
the sender's initial bandwidth estimate; the point is that the default sender
was already compressing the source hard before FFmpeg saw it. Raising the
ceiling preserves text detail going into the single final encode. It does **not**
raise the TV bitrate: the output remains the profile's 1.2/2.8/5.0 Mbps.

This adds 0.5–4 Mbps of LAN traffic between the teacher laptop and the classroom
laptop. On a weak 2.4 GHz hotspot, lower `stream.source_max_kbps` (e.g. 3000) or
set `contentHint` back to the default. On 5 GHz or Ethernet it is comfortably
within budget.

## Reproduce

```bash
./scripts/quality-test.sh                 # writes benchmarks/quality/
python3 tests/source_quality.py           # needs the controller running
```

The first script uses only FFmpeg and is safe to run anywhere. The second needs
the controller and a browser; it publishes and removes its own WHIP session.

## Caveats

- Synthetic slides are not the same as a real PowerPoint/PDF/website; use your
  actual lesson material for a final judgement.
- SSIM/PSNR correlate with sharpness but not perfectly with perceived quality.
  The zoomed image is included so you can judge with your own eyes.
- Real TV upscalers and viewing distance matter more than the last 0.2 dB.
- `x264_preset = "medium"` was also probed: it improved compression slightly but
  doubled encode time (720p: 2× realtime; 1080p: ~1.07× realtime, unsafe). Keep
  `veryfast` for 1080p; medium is an option only for 720p after testing CPU.
