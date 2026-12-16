"""Offline Windows debug build and checks for this dependency-free Android app."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
TOOLS = ROOT / ".gradle/tools"
JDK = TOOLS / "jdk17" if (TOOLS / "jdk17").exists() else Path(os.environ.get("JAVA_HOME", ""))
SDK = TOOLS / "sdk" if (TOOLS / "sdk").exists() else Path(os.environ.get("ANDROID_HOME", ""))
SRC = Path("app/src/main")
OUT = Path("app/build/outputs/apk/debug/app-debug.apk")
APK = Path("dist/study-inbox-debug.apk")
HOME = ROOT / ".gradle/home"
KEY = HOME / ".android/debug.keystore"
CONFIG = Path("app/build.gradle").read_text("utf-8")


def setting(key):
    return re.search(r"^\s*" + key + r"\s+'?([\w.]+)", CONFIG, re.MULTILINE)[1]


BT = SDK / "build-tools" / setting("buildToolsVersion")
PLATFORM = SDK / "platforms" / ("android-" + setting("compileSdk")) / "android.jar"
MIN = setting("minSdk")


def run(*command):
    subprocess.run([str(arg) for arg in command], check=True)


def java(name, *args, cp="."):
    if options.jni:
        run(sys.executable, "-B", "tools/jni_main.py", cp, name, *args)
    else:
        run(JDK / "bin/java.exe", "-cp", cp, name, *args)


def verify(apk):
    with ZipFile(apk) as archive:
        if archive.testzip() or archive.read("assets/read-groups.js") != (SRC / "assets/read-groups.js").read_bytes():
            raise RuntimeError("Invalid APK or outdated reader")
        dex = archive.read("classes.dex")
        for name in ("InboxApp", "MainActivity", "YibanActivity"):
            if ("Lorg/studyinbox/mobile/" + name + ";").encode() not in dex:
                raise RuntimeError("Missing " + name)
    run(BT / "aapt.exe", "dump", "badging", apk)
    run(BT / "zipalign.exe", "-c", "-v", "4", apk)
    java("com.android.apksigner.ApkSignerTool", "verify", "--verbose", "--print-certs", apk,
         cp=BT / "lib/apksigner.jar")
    print(apk.resolve(), apk.stat().st_size, "bytes")
    print("SHA-256", hashlib.sha256(apk.read_bytes()).hexdigest())


def assemble(work):
    # aapt (unlike AGP) needs the package name and debug flag in the merged manifest.
    ns = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", ns)
    manifest = ET.parse(SRC / "AndroidManifest.xml")
    manifest.getroot().set("package", setting("applicationId"))
    manifest.find("application").set("{" + ns + "}debuggable", "true")
    manifest.write(work / "AndroidManifest.xml", encoding="utf-8", xml_declaration=True)
    package = work / "base.apk"
    run(BT / "aapt.exe", "package", "-f", "-M", work / "AndroidManifest.xml",
        "-A", SRC / "assets", "-S", SRC / "res", "-I", PLATFORM, "-F", package, "-J", work,
        "--min-sdk-version", MIN, "--target-sdk-version", setting("targetSdk"),
        "--version-code", setting("versionCode"), "--version-name", setting("versionName"))
    classes = work / "classes"
    classes.mkdir()
    java("com.sun.tools.javac.Main", "-encoding", "UTF-8", "-source", "8", "-target", "8",
         "-bootclasspath", os.pathsep.join(map(str, (PLATFORM, BT / "core-lambda-stubs.jar"))),
         "-d", classes, work / "R.java", *sorted((SRC / "java").rglob("*.java")))
    java("com.android.tools.r8.D8", "--debug", "--min-api", MIN, "--lib", PLATFORM,
         "--output", work, *sorted(classes.rglob("*.class")), cp=BT / "lib/d8.jar")
    with ZipFile(package, "a", ZIP_DEFLATED) as archive:
        archive.write(work / "classes.dex", "classes.dex")
    aligned = work / "aligned.apk"
    run(BT / "zipalign.exe", "-f", "4", package, aligned)
    if not KEY.exists():
        java("sun.security.tools.keytool.Main", "-genkeypair", "-keystore", KEY, "-storepass",
             "android", "-keypass", "android", "-alias", "androiddebugkey", "-keyalg", "RSA",
             "-keysize", "2048", "-validity", "10000", "-dname", "CN=Android Debug,O=Android,C=US")
    signed = work / "app-debug.apk"
    java("com.android.apksigner.ApkSignerTool", "sign", "--ks", KEY, "--ks-key-alias",
         "androiddebugkey", "--ks-pass", "pass:android", "--key-pass", "pass:android",
         "--v4-signing-enabled", "false", "--out", signed, aligned, cp=BT / "lib/apksigner.jar")
    verify(signed)
    for target in (OUT, APK):
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(signed, target)
        print(target.resolve())


def checks(work):
    run("node", "--test", "checks/read-groups.test.cjs")
    java("com.sun.tools.javac.Main", "-encoding", "UTF-8", "-d", work,
         SRC / "java/org/studyinbox/mobile/Sites.java", "checks/SitesTest.java")
    java("org.studyinbox.mobile.SitesTest", cp=work)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["build", "verify", "check"])
    parser.add_argument("--jni", action="store_true", help="Use JDK 17 via JNI instead of java.exe")
    options = parser.parse_args()
    if not (JDK / "bin/server/jvm.dll").is_file() or not PLATFORM.is_file() or not BT.is_dir():
        parser.error("Need JDK 17 and Android SDK 35. See docs/安卓-适配方案.md.")
    tmp = ROOT / ".gradle/tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    KEY.parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(JAVA_HOME=str(JDK), TMP=str(tmp), TEMP=str(tmp),
                      JAVA_TOOL_OPTIONS=f'-Duser.home="{HOME}" -Djava.io.tmpdir="{tmp}" -Dfile.encoding=UTF-8 -XX:-UsePerfData')
    if options.action == "verify":
        verify(APK)
    else:
        with TemporaryDirectory(dir=tmp) as workspace:
            (checks if options.action == "check" else assemble)(Path(workspace))
