#!/bin/bash
# Baut und signiert die App: android/build.sh <Versionsnummer> <Adresse des Tools>. Die Adresse steht danach in data/android/url. Der Schlüssel liegt in data/android/ und muss erhalten bleiben,
# sonst lässt sich eine neue Version nicht über die alte installieren.
set -euo pipefail
cd "$(dirname "$0")"
VERSION=${1:?Versionsnummer angeben, z.B. 2}
OUT=$(realpath ../data)/android
mkdir -p "$OUT"; chmod 700 "$OUT"
[ -n "${2:-}" ] && echo "$2" > "$OUT/url"
URL=$(cat "$OUT/url" 2>/dev/null || true)
[[ "$URL" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?/$ ]] || { echo "Adresse angeben, z.B. android/build.sh $VERSION https://rechner.tail1234.ts.net:8444/ (https und / am Schluss)" >&2; exit 1; }
[ -f "$OUT/pass" ] || (umask 077; head -c 24 /dev/urandom | base64 | tr -d '/+=' > "$OUT/pass")
docker build -q -t family-tool-android . >/dev/null
docker run --rm --network none -u "$(id -u):$(id -g)" -e HOME=/tmp -e VERSION="$VERSION" -e URL="$URL" -v "$PWD:/src:ro" -v "$OUT:/out" family-tool-android bash -euc '
  mkdir -p /tmp/b/gen /tmp/b/cls /tmp/b/dex; cd /tmp/b
  [ -f /out/key.jks ] || keytool -genkeypair -keystore /out/key.jks -alias app -keyalg RSA -keysize 3072 -validity 20000 -dname "CN=Family Tool" -storepass:file /out/pass -keypass:file /out/pass 2>/dev/null
  aapt package -f -m -J gen -M /src/AndroidManifest.xml -S /src/res -I /sdk/android.jar --version-code $VERSION --version-name 1.$VERSION -F raw.apk
  cp -r /src/src java; sed -i "s#https://family-tool.example.ts.net:8444/#$URL#" java/ch/familytool/app/MainActivity.java; grep -qF "$URL" java/ch/familytool/app/MainActivity.java
  javac -encoding UTF-8 -Xlint:-options -source 11 -target 11 -classpath /sdk/android.jar -d cls $(find java gen -name "*.java")
  java -cp /sdk/r8.jar com.android.tools.r8.D8 --release --lib /sdk/android.jar --min-api 29 --output dex $(find cls -name "*.class")
  (cd dex && zip -q ../raw.apk classes.dex)
  zipalign -f -p 4 raw.apk out.apk
  apksigner sign --ks /out/key.jks --ks-key-alias app --ks-pass file:/out/pass --out /out/family-tool.apk out.apk
  rm -f /out/family-tool.apk.idsig
  apksigner verify -v --print-certs /out/family-tool.apk | head -8; aapt dump badging /out/family-tool.apk'
chmod 600 "$OUT/key.jks"; ls -l "$OUT"
echo "$VERSION" > "$OUT/version"   # für die Adresse des Downloads
