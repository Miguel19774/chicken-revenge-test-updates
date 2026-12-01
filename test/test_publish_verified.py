import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import publish_verified as feed


class Response(io.BytesIO):
    status = 200
    url = "https://release-assets.githubusercontent.com/asset"


class VerifyTestFeed(unittest.TestCase):
    def setUp(self):
        self.c = dict(schemaVersion=1, channel="TEST", packageName=feed.PACKAGE,
                      versionCode=243, versionName="0.3.36-test-debug", minSdk=26,
                      critical=False, apkUrl="https://github.com/"+feed.REPO+"/releases/download/test-v0.3.36/ChickenRevenge-v0.3.36-TEST.apk",
                      sizeBytes=3, sha256=hashlib.sha256(b"abc").hexdigest(),
                      changelog={"ru":"Изменения TEST","en":"TEST changes"})

    def test_only_the_expected_channel_package_tag_and_version(self):
        feed.check_candidate(self.c,"0.3.36")
        for field,value in (("packageName", "com.miguel.chickenrevenge"),("versionCode",242),
                            ("versionName","0.3.36"),("apkUrl", "https://example.com/a.apk"),
                            ("sizeBytes", True),("channel","production"),("sha256","0"*63)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                feed.check_candidate(dict(self.c,**{field:value}),"0.3.36")

    def test_download_rechecks_size_and_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst=Path(tmp)/"apk"
            for body,passes in ((b"abc",True),(b"abd",False),(b"ab",False),(b"abcd",False)):
                opener=Mock()
                opener.open.return_value=Response(body)
                with self.subTest(body=body),patch.object(feed,"build_opener",return_value=opener):
                    if passes:
                        feed.download(self.c["apkUrl"],3,self.c["sha256"],dst)
                        self.assertEqual(dst.read_bytes(),body)
                    else:
                        with self.assertRaises(ValueError):
                            feed.download(self.c["apkUrl"],3,self.c["sha256"],dst)

    def test_no_redirect_to_unknown_hosts_or_cleartext(self):
        for url in ("http://github.com/asset","https://github.com.example.com/a",
                    "https://github.com:8443/a","https://user@github.com/a"):
            self.assertFalse(feed.asset_url_allowed(url))
        self.assertTrue(feed.asset_url_allowed(Response.url))

    def test_requires_retained_signer_and_exact_signed_manifest(self):
        sig=f"Verified using v2 scheme (APK Signature Scheme v2): true\nSigner #1 certificate SHA-256 digest: {feed.SIGNER}\n"
        manifest=f"package: name='{feed.PACKAGE}' versionCode='243' versionName='0.3.36-test-debug'\nminSdkVersion:'26'\n"
        for s,m,passes in ((sig,manifest,True),(sig.replace(feed.SIGNER,"f"*64),manifest,False),
                           (sig+f"Signer #2 certificate SHA-256 digest: {feed.SIGNER}\n",manifest,False),
                           (sig,manifest.replace(".debug",""),False),(sig,manifest.replace("'243'","'242'"),False),
                           (sig,manifest.replace("'26'","'24'"),False)):
            with self.subTest(s=s==sig,m=m==manifest),patch.object(feed.subprocess,"check_output",side_effect=[s,m]):
                if passes: feed.verify_android(Path("fixture"),self.c,Path("/tools"))
                else:
                    with self.assertRaises(ValueError):
                        feed.verify_android(Path("fixture"),self.c,Path("/tools"))

    def test_only_monotonic_or_idempotent_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"version.json"
            feed.publish_local(path,self.c)
            feed.publish_local(path,dict(self.c))
            for changed in (dict(self.c,versionCode=242), dict(self.c,sha256="a"*64)):
                with self.assertRaises(ValueError):feed.publish_local(path,changed)
            self.assertEqual(json.loads(path.read_text()),self.c)
            newer=dict(self.c,versionCode=244)
            feed.publish_local(path,newer)
            self.assertEqual(json.loads(path.read_text()),newer)


if __name__ == "__main__":
    unittest.main()
