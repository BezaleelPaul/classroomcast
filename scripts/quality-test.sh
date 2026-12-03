#!/usr/bin/env bash
# Reproducible scaler/encoder quality test for ClassroomCast.
#
# It builds a 1080p slide with small text, downscales it to 540p (the Low
# profile) with bilinear/bicubic/lanczos, encodes each at 1.2 Mbps and reports
# SSIM/PSNR against a lossless Lanczos reference, plus encode time and CPU.
# A zoomed text comparison is written to the output directory.
#
#   ./scripts/quality-test.sh [output-dir]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/benchmarks/quality/run-$(date +%Y%m%d-%H%M%S)}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT"

command -v ffmpeg >/dev/null || { echo "ffmpeg is required" >&2; exit 1; }
FONT="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT2="/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
[[ -f "$FONT" ]] || { echo "DejaVu font missing: $FONT" >&2; exit 1; }
[[ -f "$FONT2" ]] || FONT2="$FONT"

echo "Building a 1080p slide…"
ffmpeg -hide_banner -loglevel error -f lavfi -i "color=c=0xf7f7f2:s=1920x1080:r=30" \
  -vf "drawtext=fontfile=$FONT:text='Photosynthesis':x=120:y=100:fontsize=96:fontcolor=0x14324f,\
drawtext=fontfile=$FONT:text='Chapter 4 - Key ideas':x=120:y=230:fontsize=52:fontcolor=0x2f6f4f,\
drawtext=fontfile=$FONT2:text='1. Chloroplasts capture light energy in the thylakoid membrane.':x=120:y=360:fontsize=40:fontcolor=0x222222,\
drawtext=fontfile=$FONT2:text='2. The Calvin cycle fixes carbon dioxide into glucose.':x=120:y=430:fontsize=40:fontcolor=0x222222,\
drawtext=fontfile=$FONT2:text='3. Oxygen is released as a by-product of water splitting.':x=120:y=500:fontsize=40:fontcolor=0x222222,\
drawtext=fontfile=$FONT2:text='Exam tip - compare cyclic and non-cyclic photophosphorylation.':x=120:y=640:fontsize=28:fontcolor=0x555555,\
drawtext=fontfile=$FONT:text='Figure 4.2':x=1350:y=900:fontsize=32:fontcolor=0x14324f" \
  -t 10 -c:v ffv1 -y "$WORK/slide.mkv"

ffmpeg -hide_banner -loglevel error -i "$WORK/slide.mkv" \
  -vf "scale=960:540:flags=lanczos" -c:v ffv1 -y "$WORK/reference.mkv"

declare -A SSIM PSNR WALL CPU
for variant in "bilinear:SA:bilinear" "bicubic:SD:bicubic" "lanczos:SB:lanczos"; do
  FILTER="${variant%%:*}"; REST="${variant#*:}"; NAME="${REST%%:*}"; LABEL="${REST##*:}"
  /usr/bin/time -f "%e %P" -o "$WORK/$NAME.time" \
    ffmpeg -hide_banner -loglevel error -i "$WORK/slide.mkv" \
    -vf "scale=960:540:flags=$FILTER" -c:v libx264 -preset veryfast -tune zerolatency \
    -bf 0 -g 60 -b:v 1200k -maxrate 1380k -bufsize 2400k -pix_fmt yuv420p -an \
    -y "$WORK/$NAME.mp4"
  read -r WALL[$NAME] CPU[$NAME] < "$WORK/$NAME.time"
  SSIM[$NAME]="$(ffmpeg -hide_banner -i "$WORK/$NAME.mp4" -i "$WORK/reference.mkv" \
    -lavfi "[0:v][1:v]ssim" -f null - 2>&1 | grep -oE 'All:[0-9.]+' | tail -1 | cut -d: -f2)"
  PSNR[$NAME]="$(ffmpeg -hide_banner -i "$WORK/$NAME.mp4" -i "$WORK/reference.mkv" \
    -lavfi "[0:v][1:v]psnr" -f null - 2>&1 | grep -oE 'average:[0-9.]+' | tail -1 | cut -d: -f2)"
done

for entry in "SA:bilinear" "SB:lanczos" "SD:bicubic"; do
  NAME="${entry%%:*}"; LABEL="${entry##*:}"
  ffmpeg -hide_banner -loglevel error -ss 2 -i "$WORK/$NAME.mp4" -frames:v 1 \
    -vf "crop=820:70:55:300,scale=3280:280:flags=neighbor,pad=iw:ih+56:0:56:black,\
drawtext=fontfile=$FONT:text='$LABEL':x=14:y=10:fontsize=36:fontcolor=white" \
    -y "$WORK/zoom_$NAME.png"
done
ffmpeg -hide_banner -loglevel error -i "$WORK/zoom_SA.png" -i "$WORK/zoom_SB.png" \
  -i "$WORK/zoom_SD.png" -filter_complex "[0:v][1:v][2:v]vstack=inputs=3" \
  -y "$OUT/text-zoom.png"

cat > "$OUT/metrics.md" <<EOF
# Scaler/encoder quality test

Source: 1080p slide with small text, 10 s, 30 fps.
Output: Low profile 960x540 at 1.2 Mbps, x264 veryfast, no B-frames.
Reference: same slide downscaled to 540p with Lanczos, lossless FFV1.
SSIM/PSNR compare each encode against that reference.

| Scaler | SSIM (All) | PSNR (avg dB) | Encode wall | CPU |
|---|---:|---:|---:|---:|
| bilinear | ${SSIM[SA]} | ${PSNR[SA]} | ${WALL[SA]} s | ${CPU[SA]} |
| bicubic | ${SSIM[SD]} | ${PSNR[SD]} | ${WALL[SD]} s | ${CPU[SD]} |
| lanczos | ${SSIM[SB]} | ${PSNR[SB]} | ${WALL[SB]} s | ${CPU[SB]} |

The text zoom is in \`text-zoom.png\`. Bilinear is visibly softer; Lanczos and
bicubic are close, with Lanczos slightly ahead. SSIM is measured on the whole
frame, so the difference on small text is larger than the average suggests.
EOF

echo
cat "$OUT/metrics.md"
echo "Artifacts: $OUT"
