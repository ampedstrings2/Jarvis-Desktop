$ErrorActionPreference = 'Stop'

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $randomAccessStreamType = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage, ContentType=WindowsRuntime]
    $memoryStreamType = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage, ContentType=WindowsRuntime]
    $dataWriterType = [Windows.Storage.Streams.DataWriter, Windows.Storage, ContentType=WindowsRuntime]
    $bitmapDecoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $softwareBitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
    $ocrEngineType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation.UniversalApiContract, ContentType=WindowsRuntime]
    $ocrResultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation.UniversalApiContract, ContentType=WindowsRuntime]
    $engine = $ocrEngineType::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) { throw 'Windows has no OCR language pack available for the current user.' }

    function Wait-WinRtOperation($operation, [Type]$resultType) {
        $method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
            $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
            $_.GetGenericArguments().Length -eq 1 -and $_.GetParameters().Length -eq 1 -and
            $_.ToString().Contains('Windows.Foundation.IAsyncOperation`1[TResult]')
        } | Select-Object -First 1
        if ($null -eq $method) { throw 'Could not bind Windows OCR async operations.' }
        $task = $method.MakeGenericMethod($resultType).Invoke($null, @($operation))
        $task.Wait()
        return $task.Result
    }

    [Console]::Out.WriteLine('{"ready":true}')
    [Console]::Out.Flush()
    while ($null -ne ($line = [Console]::In.ReadLine())) {
        try {
            $request = ConvertFrom-Json -InputObject $line
            $inputPath = [string]$request.path
            $tempPng = $null
            if ([IO.Path]::GetExtension($inputPath).ToLowerInvariant() -eq '.gif') {
                Add-Type -AssemblyName System.Drawing
                $sourceImage = [System.Drawing.Image]::FromFile($inputPath)
                if ([long]$sourceImage.Width * [long]$sourceImage.Height -gt 100000000) {
                    $sourceImage.Dispose()
                    throw 'GIF dimensions exceed the OCR limit.'
                }
                $tempPng = [IO.Path]::ChangeExtension([IO.Path]::GetTempFileName(), '.png')
                $frame = New-Object System.Drawing.Bitmap $sourceImage.Width, $sourceImage.Height
                $graphics = [System.Drawing.Graphics]::FromImage($frame)
                $graphics.DrawImage($sourceImage, 0, 0, $sourceImage.Width, $sourceImage.Height)
                $frame.Save($tempPng, [System.Drawing.Imaging.ImageFormat]::Png)
                $graphics.Dispose()
                $frame.Dispose()
                $sourceImage.Dispose()
                $inputPath = $tempPng
            }
            $bytes = [IO.File]::ReadAllBytes($inputPath)
            if ($tempPng) { Remove-Item -LiteralPath $tempPng -Force }
            $stream = $memoryStreamType::new()
            $writer = $dataWriterType::new($stream.GetOutputStreamAt(0))
            $writer.WriteBytes($bytes)
            $null = Wait-WinRtOperation ($writer.StoreAsync()) ([uint32])
            $null = $writer.DetachStream()
            $null = $stream.Seek(0)
            $decoder = Wait-WinRtOperation ($bitmapDecoderType::CreateAsync($stream)) $bitmapDecoderType
            $bitmap = Wait-WinRtOperation ($decoder.GetSoftwareBitmapAsync()) $softwareBitmapType
            $result = Wait-WinRtOperation ($engine.RecognizeAsync($bitmap)) $ocrResultType
            $text = (($result.Lines | ForEach-Object { $_.Text }) -join "`n")
            $null = $writer.Dispose()
            $null = $stream.Dispose()
            [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ text = $text; error = '' } -Compress))
        } catch {
            [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ text = ''; error = $_.Exception.ToString() } -Compress))
        }
        [Console]::Out.Flush()
    }
} catch {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ ready = $false; error = $_.Exception.Message } -Compress))
    [Console]::Out.Flush()
}
