#!/data/data/com.termux/files/usr/bin/bash
set -e
pkg update -y
pkg upgrade -y
pkg install -y python ffmpeg
python -m pip install -U pip yt-dlp
chmod +x start.sh app/fb_bulk_tool.py
printf '\nInstallation completed.\nRun: bash start.sh\n'
