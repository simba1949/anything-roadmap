$repoRoot = Split-Path -Parent $PSScriptRoot
$cacheRoot = Join-Path $repoRoot 'temp/pycache'
$previousPrefix = $env:PYTHONPYCACHEPREFIX
$pythonArgs = @('-X', "pycache_prefix=$cacheRoot") + $args
$pythonStatus = 1

try {
    $env:PYTHONPYCACHEPREFIX = $cacheRoot
    if ($MyInvocation.ExpectingInput) {
        $input | & python @pythonArgs
    } else {
        & python @pythonArgs
    }
    $pythonStatus = $LASTEXITCODE
} finally {
    $env:PYTHONPYCACHEPREFIX = $previousPrefix
}

exit $pythonStatus
