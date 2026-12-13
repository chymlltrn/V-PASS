param([string]$Folder)
$ErrorActionPreference="Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Length -eq 1 -and $_.GetGenericArguments().Length -eq 1 } | Select-Object -First 1)
function Receive-Operation($Op,$Type){
  $t=$asTask.MakeGenericMethod($Type).Invoke($null,@($Op))
  return $t.GetAwaiter().GetResult()
}
$language=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object {$_.LanguageTag -like 'zh-Hans*'} | Select-Object -First 1
if (!$language){throw 'Chinese OCR unavailable'}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
$enc=[System.Text.UTF8Encoding]::new($false)
while ($true) {
 $name=[Console]::ReadLine()
 if (!$name){break}
 if ($name -notmatch '^[a-zA-Z0-9_-]+$'){throw 'Invalid page'}
 $src=Join-Path $Folder "$name.png"
 $result=Join-Path $Folder "$name.txt"
 $stream=$null
 $bmp=$null
 try {
   $f=Receive-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($src)) ([Windows.Storage.StorageFile])
   $stream=Receive-Operation ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
   $dec=Receive-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
   $bmp=Receive-Operation ($dec.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,[Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
   $ocr=Receive-Operation ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
   [IO.File]::WriteAllText($result,($ocr.Lines.Text -join [Environment]::NewLine),$enc)
   [Console]::WriteLine('OK')
 } catch { [Console]::WriteLine("ERR "+$_.Exception.Message) }
 finally {if($bmp){$bmp.Dispose()};if ($stream){$stream.Dispose()}}
}
