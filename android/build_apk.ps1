# 构建 ZF AI 安卓 APK（不依赖 Gradle，只用 Android SDK 的 aapt2 / javac / d8 / zipalign / apksigner）
# 用法：pwsh -File android\build_apk.ps1
param(
    [string]$VersionName = "1.0.0",
    [int]$VersionCode = 1
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $here

$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "C:\Android\sdk" }
# 取最高的 build-tools 版本；34.0.0 自带的 d8 (R8 8.2.2) 处理 JDK 21 编译的匿名类会崩，需 35+
$buildToolsRoot = Join-Path $sdk "build-tools"
$btVersion = Get-ChildItem $buildToolsRoot -Directory -ErrorAction SilentlyContinue |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (-not $btVersion) { throw "没有安装 build-tools：$buildToolsRoot" }
$buildTools = $btVersion.FullName
$androidJar = Join-Path $sdk "platforms\android-34\android.jar"
$jdk = "C:\Program Files\Java\jdk-21"

foreach ($p in @($buildTools, $androidJar, $jdk)) {
    if (-not (Test-Path $p)) { throw "缺少构建依赖：$p（先装 Android SDK：platforms;android-34 / build-tools;34.0.0+）" }
}

$env:JAVA_HOME = $jdk
$env:PATH = "$jdk\bin;$buildTools;$env:PATH"

$app = Join-Path $here "app\src\main"
$build = Join-Path $here "build"
$outDir = Join-Path $projectRoot "dist\android"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

if (Test-Path $build) { Remove-Item -Recurse -Force $build }
New-Item -ItemType Directory -Force -Path "$build\gen", "$build\classes", "$build\dex" | Out-Null

Write-Host "[1/7] 编译资源"
& "$buildTools\aapt2.exe" compile --dir "$app\res" -o "$build\res.zip"
if ($LASTEXITCODE -ne 0) { throw "aapt2 compile 失败" }

Write-Host "[2/7] 链接资源与清单"
& "$buildTools\aapt2.exe" link `
    -o "$build\base.apk" `
    -I $androidJar `
    --manifest "$app\AndroidManifest.xml" `
    --java "$build\gen" `
    --min-sdk-version 23 `
    --target-sdk-version 34 `
    --version-code $VersionCode `
    --version-name $VersionName `
    --no-version-vectors `
    "$build\res.zip"
if ($LASTEXITCODE -ne 0) { throw "aapt2 link 失败" }

Write-Host "[3/7] 编译 Java"
$sources = @()
$sources += Get-ChildItem -Path "$app\java" -Recurse -Filter *.java | ForEach-Object { $_.FullName }
$sources += Get-ChildItem -Path "$build\gen" -Recurse -Filter *.java | ForEach-Object { $_.FullName }
& "$jdk\bin\javac.exe" -encoding UTF-8 -source 8 -target 8 -nowarn `
    -bootclasspath $androidJar `
    -d "$build\classes" $sources
if ($LASTEXITCODE -ne 0) { throw "javac 失败" }

Write-Host "[4/7] 转 dex"
& "$jdk\bin\jar.exe" cf "$build\classes.jar" -C "$build\classes" .
& "$buildTools\d8.bat" --min-api 23 --lib $androidJar --output "$build\dex" "$build\classes.jar"
if ($LASTEXITCODE -ne 0) { throw "d8 失败" }

Write-Host "[5/7] 打包"
Copy-Item "$build\base.apk" "$build\unaligned.apk" -Force
& "C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe" -c @"
import shutil, sys, zipfile
src, dst, dex = sys.argv[1], sys.argv[2], sys.argv[3]
shutil.copyfile(src, dst)
with zipfile.ZipFile(dst, 'a', zipfile.ZIP_DEFLATED) as z:
    z.write(dex, 'classes.dex')
print('dex 已写入')
"@ "$build\unaligned.apk" "$build\aligned.apk" "$build\dex\classes.dex"
if ($LASTEXITCODE -ne 0) { throw "写 dex 失败" }

& "$buildTools\zipalign.exe" -f 4 "$build\aligned.apk" "$build\aligned4.apk"
if ($LASTEXITCODE -ne 0) { throw "zipalign 失败" }

Write-Host "[6/7] 签名"
$ksDir = Join-Path $here "keystore"
New-Item -ItemType Directory -Force -Path $ksDir | Out-Null
$ks = Join-Path $ksDir "zfai-release.jks"
$storePass = "zfai-2026-release"
if (-not (Test-Path $ks)) {
    Write-Host "  生成签名证书（首次）"
    & "$jdk\bin\keytool.exe" -genkeypair -v `
        -keystore $ks -alias zfai -keyalg RSA -keysize 2048 -validity 10000 `
        -storepass $storePass -keypass $storePass `
        -dname "CN=ZF AI, OU=ZF, O=ZF AI, L=Kaifeng, C=CN" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "keytool 失败" }
}

$apkOut = Join-Path $outDir "ZF-AI-$VersionName.apk"
& "$buildTools\apksigner.bat" sign `
    --ks $ks --ks-key-alias zfai `
    --ks-pass "pass:$storePass" --key-pass "pass:$storePass" `
    --out $apkOut "$build\aligned4.apk"
if ($LASTEXITCODE -ne 0) { throw "apksigner 失败" }

Write-Host "[7/7] 校验"
& "$buildTools\apksigner.bat" verify --print-certs $apkOut | Select-Object -First 4
& "$buildTools\aapt2.exe" dump badging $apkOut | Select-String -Pattern "package:|application-label:|sdkVersion|targetSdkVersion"

$size = [math]::Round((Get-Item $apkOut).Length / 1KB, 1)
Write-Host ""
Write-Host "完成：$apkOut  ($size KB)"
