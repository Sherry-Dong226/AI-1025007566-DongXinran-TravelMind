param([string[]]$Only = @())
$ErrorActionPreference = "Continue"
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$ws   = "C:\Users\ASUS\Documents\deepseek-harness\default-workspace"
$out  = Join-Path $ws "shots"
$prof = Join-Path $ws "_edge_prof"
New-Item -ItemType Directory -Force -Path $out, $prof | Out-Null

$jobs = @(
  @{ name = "ui_family";       url = "http://127.0.0.1:8765/?demo=family";               size = "1600,1580" },
  @{ name = "ui_family_budget";url = "http://127.0.0.1:8765/?demo=family&tab=budget";    size = "1600,1150" },
  @{ name = "ui_family_prov";  url = "http://127.0.0.1:8765/?demo=family&tab=prov";      size = "1600,1250" },
  @{ name = "ui_photo";        url = "http://127.0.0.1:8765/?demo=photo";                size = "1600,1580" },
  @{ name = "ui_rain_diff";    url = "http://127.0.0.1:8765/?demo=rain&tab=diff";        size = "1600,1250" },
  @{ name = "ui_budget_cut";   url = "http://127.0.0.1:8765/?demo=budget&tab=diff";      size = "1600,1250" },
  @{ name = "ui_beijing";      url = "http://127.0.0.1:8765/?demo=beijing";              size = "1600,1580" },
  @{ name = "ui_hangzhou";     url = "http://127.0.0.1:8765/?demo=multi";                size = "1600,1580" },
  @{ name = "ui_trace";        url = "http://127.0.0.1:8765/?demo=family&tab=trace";     size = "1600,1250" },
  @{ name = "ui_multi2";       url = "http://127.0.0.1:8765/?demo=multi2";              size = "1600,1700" },
  @{ name = "ui_sync";         url = "http://127.0.0.1:8765/?demo=beijing&sync=1";      size = "1600,1450" }
)

foreach ($j in $jobs) {
  if ($Only.Count -gt 0 -and ($Only -notcontains $j.name)) { continue }
  $png = Join-Path $out ($j.name + ".png")
  if (Test-Path $png) { Remove-Item $png -Force }
  $args = @(
    "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
    "--user-data-dir=$prof", "--window-size=$($j.size)",
    "--virtual-time-budget=15000", "--screenshot=$png", $j.url
  )
  $p = Start-Process -FilePath $edge -ArgumentList $args -PassThru -Wait -WindowStyle Hidden
  if (Test-Path $png) {
    Write-Output ("OK   {0}  {1} KB" -f $j.name, [int]((Get-Item $png).Length / 1024))
  } else {
    Write-Output ("FAIL {0}  exit={1}" -f $j.name, $p.ExitCode)
  }
}
