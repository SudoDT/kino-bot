#!/usr/bin/env bash
# ==========================================================================
# KinoBot — transcode one video into HLS renditions (240p/360p/720p/1080p)
# Usage: bash scripts/transcode.sh <source.mp4> <movies|episodes> <content_id>
# ==========================================================================
set -euo pipefail

SRC="${1:?source file required}"
KIND="${2:?kind (movies|episodes) required}"
CONTENT_ID="${3:?content id required}"

STORAGE="${STORAGE_DIR:-/srv/kinobot/storage}"
OUT_BASE="$STORAGE/hls/$KIND/$CONTENT_ID"
SEG=6

if ! command -v ffmpeg &>/dev/null; then
  echo "ffmpeg is required: apt install -y ffmpeg" >&2
  exit 1
fi

declare -A HEIGHT=( [240p]=240 [360p]=360 [720p]=720 [1080p]=1080 )
declare -A MAXRATE=( [240p]=350k [360p]=700k [720p]=2200k [1080p]=4500k )

for q in 240p 360p 720p 1080p; do
  out="$OUT_BASE/$q"
  mkdir -p "$out"
  echo "==> $q"
  ffmpeg -y -loglevel error -stats -i "$SRC" \
    -vf "scale=-2:${HEIGHT[$q]}" \
    -c:v libx264 -preset veryfast -profile:v main -crf 21 \
    -maxrate "${MAXRATE[$q]}" -bufsize "$((${MAXRATE[$q]%k} * 2))k" \
    -c:a aac -b:a 128k -ac 2 \
    -hls_time "$SEG" -hls_playlist_type vod \
    -hls_segment_filename "$out/seg_%05d.ts" \
    -f hls "$out/index.m3u8"
done

{
  echo "#EXTM3U"
  echo "#EXT-X-VERSION:3"
  for q in 240p 360p 720p 1080p; do
    h=${HEIGHT[$q]}
    bw=$(( ${MAXRATE[$q]%k} * 1000 ))
    w=$(( h * 16 / 9 ))
    echo "#EXT-X-STREAM-INF:BANDWIDTH=$bw,RESOLUTION=${w}x${h}"
    echo "$q/index.m3u8"
  done
} > "$OUT_BASE/master.m3u8"

echo "==> Done: $OUT_BASE/master.m3u8"
echo "    Register the renditions from the admin panel so the API knows about them."
