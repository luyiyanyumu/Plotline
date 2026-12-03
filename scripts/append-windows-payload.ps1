function Add-AppendedPayload {
    param([string]$ExecutablePath, [string]$ArchivePath, [string]$ExpectedSha256)
    $destination = [System.IO.File]::Open($ExecutablePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
    $source = $null; $hasher = $null; $copy = $null
    try {
        $source = [System.IO.File]::Open($ArchivePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
        [long]$offset = $destination.Length
        [long]$length = $source.Length
        if ($offset -lt 64 -or $length -lt 22 -or $offset -gt ([long]::MaxValue - $length - 64)) { throw 'Invalid appended payload size.' }
        $destination.Position = $offset
        $hasher = [System.Security.Cryptography.SHA256]::Create()
        $copy = [System.Security.Cryptography.CryptoStream]::new($destination, $hasher, [System.Security.Cryptography.CryptoStreamMode]::Write, $true)
        $source.CopyTo($copy, 1MB)
        $copy.FlushFinalBlock()
        $digest = $hasher.Hash
        $sha256 = [BitConverter]::ToString($digest).Replace('-', '').ToLowerInvariant()
        if ($destination.Position -ne $offset + $length -or ($ExpectedSha256 -and $ExpectedSha256 -ne $sha256)) { throw 'Appended payload differs from the verified archive.' }
        $footer = New-Object byte[] 64
        [System.Text.Encoding]::ASCII.GetBytes("CodeAgentZipV1`0`0").CopyTo($footer, 0)
        [BitConverter]::GetBytes([UInt64]$offset).CopyTo($footer, 16)
        [BitConverter]::GetBytes([UInt64]$length).CopyTo($footer, 24)
        $digest.CopyTo($footer, 32)
        $destination.Write($footer, 0, $footer.Length)
        $destination.Flush($true)
        return [pscustomobject]@{ offset = $offset; length = $length; sha256 = $sha256 }
    } finally {
        if ($copy) { $copy.Dispose() }
        if ($hasher) { $hasher.Dispose() }
        if ($source) { $source.Dispose() }
        $destination.Dispose()
    }
}
