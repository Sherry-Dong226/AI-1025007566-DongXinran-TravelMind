param(
  [string]$Base = "https://travelmind-qz90.onrender.com",
  [int]$Budget = 30000,
  [string[]]$Only = @()
)
$ErrorActionPreference = "Continue"
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$ws   = "C:\Users\ASUS\Documents\deepseek-harness\default-workspace"
$out  = Join-Path $ws "shots"
$prof = Join-Path $ws "_edge_prof"
New-Item -ItemType Directory -Force -Path $out, $prof | Out-Null

$jobs = @(
  @{ name = "ui_family";       url = "$Base/?demo=family";               size = "1600,1700" },
  @{ name = "ui_family_budget";url = "$Base/?demo=family&tab=budget";    size = "1600,1200" },
  @{ name = "ui_family_prov";  url = "$Base/?demo=family&tab=prov";      size = "1600,1300" },
  @{ name = "ui_photo";        url = "$Base/?demo=photo";                size = "1600,1700" },
  @{ name = "ui_rain_diff";    url = "$Base/?demo=rain&tab=diff";        size = "1600,1300" },
  @{ name = "ui_budget_cut";   url = "$Base/?demo=budget&tab=diff";      size = "1600,1300" },
  @{ name = "ui_beijing";      url = "$Base/?demo=beijing";              size = "1600,1700" },
  @{ name = "ui_hangzhou";     url = "$Base/?demo=multi";                size = "1600,1700" },
  @{ name = "ui_trace";        url = "$Base/?demo=family&tab=trace";     size = "1600,1300" },
  @{ name = "ui_multi2";       url = "$Base/?demo=multi2";               size = "1600,1900" },
  @{ name = "ui_sync";         url = "$Base/?demo=beijing&sync=1";       size = "1600,1500" }
)

foreach ($j in $jobs) {
  if ($Only.Count -gt 0 -and ($Only -notcontains $j.name)) { continue }
  $png = Join-Path $out ($j.name + ".png")
  if (Test-Path $png) { Remove-Item $png -Force }
  $args = @(
    "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
    "--user-data-dir=$prof", "--window-size=$($j.size)",
    "--virtual-time-budget=$Budget", "--screenshot=$png", $j.url
  )
  $p = Start-Process -FilePath $edge -ArgumentList $args -PassThru -Wait -WindowStyle Hidden
  Start-Sleep -Seconds 3   # spacing avoids AMap tile rate-limit (blank map)
  if (Test-Path $png) {
    Write-Output ("OK   {0}  {1} KB" -f $j.name, [int]((Get-Item $png).Length / 1024))
  } else {
    Write-Output ("FAIL {0}  exit={1}" -f $j.name, $p.ExitCode)
  }
}
