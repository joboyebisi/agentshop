# Records your main screen to video/out/chatgpt.mp4. Press q in this window to stop.
$ff = & "$PSScriptRoot\..\.venv\Scripts\python.exe" -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"
& $ff -y -f gdigrab -framerate 30 -i desktop -c:v libx264 -preset ultrafast -crf 23 -pix_fmt yuv420p "$PSScriptRoot\out\chatgpt.mp4"
