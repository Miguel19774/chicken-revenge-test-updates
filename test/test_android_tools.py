import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import publish_verified as feed


def run(*args):
    result=subprocess.run([str(a) for a in args], capture_output=True, text=True)
    if result.returncode:
        diagnostic=re.sub(r"(?i)[a-f0-9]{64}", "[redacted]", result.stderr+result.stdout)
        raise RuntimeError(Path(args[0]).name+" failed: "+diagnostic[-1200:])
    return result.stdout


class AndroidToolsTest(unittest.TestCase):
    def test_real_signature_and_android_manifest(self):
        sdk = Path(os.environ["ANDROID_HOME"])
        tools = sdk/"build-tools"/"35.0.0"
        jar = sdk/"platforms"/"android-35"/"android.jar"
        self.assertTrue(jar.is_file() and (tools/"apksigner").is_file())
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            manifest = work/"AndroidManifest.xml"
            manifest.write_text(
                '<manifest xmlns:android="http://schemas.android.com/apk/res/android" '
                'package="com.miguel.chickenrevenge.debug" android:versionCode="243" '
                'android:versionName="0.3.36-test-debug">'
                '<uses-sdk android:minSdkVersion="26" android:targetSdkVersion="35"/>'
                '<application android:hasCode="false"/></manifest>')
            unsigned, aligned, apk = (work/n for n in ("unsigned.apk","aligned.apk","sample.apk"))
            run(tools/"aapt2","link","-I",jar,"--manifest",manifest,"-o",unsigned)
            run(tools/"zipalign","-f","4",unsigned,aligned)
            password = work/"pass"
            password.touch(mode=0o600)
            password.write_text(secrets.token_hex(32)+"\n")
            keystore = work/"disposable.p12"
            run("keytool","-genkeypair","-alias","fixture","-keyalg","RSA","-keysize","2048",
                "-storetype","PKCS12","-dname","CN=Disposable TEST-feed verifier fixture",
                "-validity","2","-keystore",keystore,"-storepass:file",password,
                "-keypass:file",password)
            run(tools/"apksigner","sign","--ks",keystore,"--ks-key-alias","fixture",
                "--ks-pass","file:"+str(password),"--ks-type","PKCS12","--min-sdk-version","26","--out",apk,aligned)
            certificate = run(tools/"apksigner","verify","--print-certs",apk)
            fixture_signer = re.search(r"certificate SHA-256 digest: ([a-f0-9]{64})",certificate)[1]
            self.assertNotEqual(fixture_signer,feed.SIGNER)
            c = {"versionName":"0.3.36-test-debug","versionCode":243,"minSdk":26}
            with self.assertRaisesRegex(ValueError,"signing identity"):
                feed.verify_android(apk,c,tools)
            # Use only the throwaway trust anchor inside this local positive control.
            with patch.object(feed,"SIGNER",fixture_signer):
                feed.verify_android(apk,c,tools)
                with self.assertRaisesRegex(ValueError,"manifest"):
                    feed.verify_android(apk,dict(c,versionCode=244),tools)
                raw=apk.read_bytes()
                apk.write_bytes(raw[:len(raw)//2])
                with self.assertRaises(subprocess.CalledProcessError):
                    feed.verify_android(apk,c,tools)


if __name__ == "__main__":
    unittest.main()
