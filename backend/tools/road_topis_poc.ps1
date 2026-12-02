param(
    [string]$LinkId = '1220003800',
    [string]$EnvPath = '.env'
)

# Read-only standalone probe. Never print the key or a full request URL.
if ($LinkId -notmatch '^\d{10}$') { throw 'LinkId must be ten digits.' }
$resolvedEnv = (Resolve-Path -LiteralPath $EnvPath).Path
$entry = Get-Content -LiteralPath $resolvedEnv | Where-Object { $_ -match '^SEOUL_OPEN_API_KEY=' } | Select-Object -Last 1
if (-not $entry) { throw 'SEOUL_OPEN_API_KEY is not configured.' }
$apiKey = ($entry -split '=', 2)[1].Trim()
if (-not $apiKey) { throw 'SEOUL_OPEN_API_KEY is empty.' }

function Read-SeoulApi([string]$service, [int]$endIndex) {
    $url = 'http://openapi.seoul.go.kr:8088/' + [uri]::EscapeDataString($apiKey) + "/xml/$service/1/$endIndex/$LinkId"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    try {
        $response = Invoke-WebRequest -Uri $url -TimeoutSec 12
        $watch.Stop()
        [xml]$xml = $response.Content
        $code = $xml.SelectSingleNode('//RESULT/CODE')?.InnerText
        if ($response.StatusCode -ne 200 -or $code -ne 'INFO-000') { throw "$service response code $code" }
        return [pscustomobject]@{
            Service = $service
            Http = $response.StatusCode
            Code = $code
            Total = [int]$xml.SelectSingleNode('//list_total_count').InnerText
            Rows = @($xml.SelectNodes('//row'))
            Milliseconds = $watch.ElapsedMilliseconds
        }
    } catch {
        throw "$service failed (request URL and key omitted): $($_.Exception.GetType().Name)"
    }
}

$traffic = Read-SeoulApi 'TrafficInfo' 1
$link = Read-SeoulApi 'LinkInfo' 1
$vertices = Read-SeoulApi 'LinkVerInfo' 1000
$ids = @($traffic.Rows[0].link_id, $link.Rows[0].link_id) + @($vertices.Rows | ForEach-Object { $_.link_id })
if (@($ids | Where-Object { $_ -ne $LinkId }).Count -gt 0) { throw 'Link ID mismatch.' }
$sequence = @($vertices.Rows | ForEach-Object { [int]$_.ver_seq })
if ($sequence.Count -ne $vertices.Total -or $sequence.Count -lt 2 -or @($sequence | Sort-Object -Unique).Count -ne $sequence.Count) {
    throw 'Vertex count or sequence is incomplete.'
}

[pscustomobject]@{
    LinkId = $LinkId
    RoadName = [string]$link.Rows[0].road_name
    SpeedKmh = [double]$traffic.Rows[0].prcs_spd
    TravelSeconds = [double]$traffic.Rows[0].prcs_trv_time
    VertexCount = $vertices.Total
    VertexBoundsTm = [pscustomobject]@{
        MinX = (@($vertices.Rows | ForEach-Object { [double]$_.grs80tm_x }) | Measure-Object -Minimum).Minimum
        MaxX = (@($vertices.Rows | ForEach-Object { [double]$_.grs80tm_x }) | Measure-Object -Maximum).Maximum
        MinY = (@($vertices.Rows | ForEach-Object { [double]$_.grs80tm_y }) | Measure-Object -Minimum).Minimum
        MaxY = (@($vertices.Rows | ForEach-Object { [double]$_.grs80tm_y }) | Measure-Object -Maximum).Maximum
    }
    Calls = 3
    DurationsMs = [pscustomobject]@{ TrafficInfo = $traffic.Milliseconds; LinkInfo = $link.Milliseconds; LinkVerInfo = $vertices.Milliseconds }
} | ConvertTo-Json -Depth 4
