"""Offline printed header recognition. Only the header strip enters the OCR process."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import subprocess

from PIL import Image


# The inbox Windows Runtime OCR engine is accessible from Windows PowerShell 5.
# This script is constant. PNG bytes travel via a pipe, never as commands or paths.
_WINDOWS_OCR = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$method = [System.WindowsRuntimeSystemExtensions].GetMethods() |
    Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and
        $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 } |
    Select-Object -First 1
function Wait-Recognition($operation, $kind) {
    $task = $method.MakeGenericMethod($kind).Invoke($null, @($operation))
    return $task.GetAwaiter().GetResult()
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (!$engine) { exit 1 }
$data = [System.IO.MemoryStream]::new()
[Console]::OpenStandardInput().CopyTo($data)
$data.Position = 0
$source = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($data)
$decoder = Wait-Recognition ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($source)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Wait-Recognition ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result = Wait-Recognition ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$words = @(foreach ($line in $result.Lines) {
    foreach ($word in $line.Words) {
        $r = $word.BoundingRect
        [pscustomobject]@{ text=$word.Text; x=($r.X+$r.Width/2); y=($r.Y+$r.Height/2) }
    }
})
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::WriteLine((ConvertTo-Json -InputObject $words -Compress))
"""


def read_headers(strip: Image.Image, bounds: list[int]) -> list[str] | None:
    """Return literal OCR by column, or None when no local engine was available."""
    if os.name != "nt":
        return None
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    scale = min(2.5, 3200 / strip.width, 1500 / strip.height)
    image = strip.resize((max(1, round(strip.width*scale)), max(1, round(strip.height*scale))))
    with BytesIO() as buf:
        image.save(buf, format="PNG")
        try:
            result = subprocess.run(
                [str(shell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_OCR],
                input=buf.getvalue(), capture_output=True, check=True,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=12,
            )
            words = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
    labels = []
    for left, right in zip(bounds, bounds[1:]):
        label = " ".join(w["text"] for w in words if left*scale <= w["x"] < right*scale)
        labels.append(label.strip()[:300])
    return labels
