"""Swap scene 5 for the ChatGPT purchase recording, sped up to fit its narration, and rebuild the final video."""
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

OUT = Path(__file__).parent / "out"
ff = imageio_ffmpeg.get_ffmpeg_exe()


def length(p):
    info = subprocess.run([ff, "-i", str(p)], capture_output=True, text=True).stderr
    h, m, s = info.split("Duration: ")[1].split(",")[0].split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


start = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0  # seconds to skip at the start of the capture
clip, audio = OUT / "chatgpt.mp4", OUT / "s5chat.mp3"
L = round(length(audio) + 1.2, 2)
src = length(clip) - start
speed = max(1.0, src / L)
vf = (f"[0:v]setpts=(PTS-STARTPTS)/{speed:.4f},scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=0xf6f3ec,"
      f"fps=30,tpad=stop_mode=clone:stop_duration=5,trim=0:{L},setpts=PTS-STARTPTS,format=yuv420p,fade=t=in:st=0:d=0.45,fade=t=out:st={L - 0.45}:d=0.45[v];"
      f"[1:a]aresample=48000,adelay=550:all=1,apad,atrim=0:{L},afade=t=out:st={L - 0.25}:d=0.25[a]")
subprocess.run([ff, "-y", "-loglevel", "error", "-ss", str(start), "-i", str(clip), "-i", str(audio), "-filter_complex", vf, "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-b:a", "160k", "-ac", "2", str(OUT / "part_s5.mp4")], check=True)
final = OUT / "agentshop-demo-chatgpt.mp4"
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(OUT / "parts.txt"), "-c", "copy", "-movflags", "+faststart", str(final)], check=True)
print(f"speed x{speed:.2f}", final, round(length(final), 1), "s")
