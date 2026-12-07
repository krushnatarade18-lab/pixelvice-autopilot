import unittest
import urllib.request

from src.download_latest_live_scan import SafeArtifactRedirect


class ArtifactRedirectTests(unittest.TestCase):
    def make_request(self):
        return urllib.request.Request(
            "https://api.github.com/repos/example/repo/actions/artifacts/1/zip",
            headers={
                "Authorization": "Bearer test-token",
                "Accept": "application/vnd.github+json"
            }
        )

    def test_cross_host_signed_download_does_not_receive_api_token(self):
        request = self.make_request()
        redirected = SafeArtifactRedirect().redirect_request(
            request, None, 302, "Found", {}, "https://objects.example-cdn.net/signed.zip"
        )
        self.assertIsNotNone(redirected)
        self.assertIsNone(redirected.get_header("Authorization"))
        self.assertEqual(
            redirected.get_header("Accept"),
            "application/vnd.github+json"
        )

    def test_same_host_redirect_preserves_api_authentication(self):
        request = self.make_request()
        redirected = SafeArtifactRedirect().redirect_request(
            request, None, 302, "Found", {},
            "https://api.github.com/repos/example/repo/actions/artifacts/1/zip?download=1"
        )
        self.assertEqual(redirected.get_header("Authorization"), "Bearer test-token")


if __name__ == "__main__":
    unittest.main()
