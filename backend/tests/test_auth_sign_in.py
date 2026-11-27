import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from app.routes import auth_routes


class AuthSignInTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.add_middleware(SessionMiddleware, secret_key="test-session")
        app.include_router(auth_routes.router, prefix="/auth")
        self.db = MagicMock()
        app.dependency_overrides[auth_routes.get_db] = lambda: self.db
        self.client = TestClient(app, follow_redirects=False)
        self.addCleanup(self.client.close)
        self.google = SimpleNamespace(
            authorize_redirect=AsyncMock(return_value=RedirectResponse("https://accounts.google.com/")),
            authorize_access_token=AsyncMock(return_value={"userinfo": {"email": "wrong@example.com"}}),
        )
        self.enterContext(patch.object(auth_routes, "oauth", SimpleNamespace(google=self.google)))
        self.enterContext(patch.object(auth_routes.settings, "FRONTEND_URL", "https://split.example"))
        self.enterContext(patch.object(auth_routes.settings, "ALLOWED_EMAILS", {"allowed@example.com"}))

    def test_unauthorized_email_returns_to_sign_in_without_creating_session(self):
        response = self.client.get("/auth/callback")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "https://split.example/login?error=unauthorized")
        self.assertNotIn("auth_session", response.cookies)
        self.db.query.assert_not_called()

    def test_retry_offers_google_account_picker_and_can_return_to_localhost(self):
        self.client.get("/auth/login", params={"next": "http://localhost:5173"})
        self.assertEqual(self.google.authorize_redirect.await_args.kwargs["prompt"], "select_account")

        response = self.client.get("/auth/callback")
        self.assertEqual(response.headers["location"], "http://localhost:5173/login?error=unauthorized")
        self.assertEqual(
            self.client.get("/auth/callback").headers["location"],
            "https://split.example/login?error=unauthorized",
        )

    def test_allowed_email_still_reaches_finalize(self):
        self.google.authorize_access_token.return_value = {"userinfo": {"email": "allowed@example.com"}}

        response = self.client.get("/auth/callback")

        redirect = urlsplit(response.headers["location"])
        self.assertEqual(redirect.path, "/finalize")
        token = parse_qs(redirect.query)["token"][0]
        self.assertEqual(auth_routes._finalize_serializer.loads(token), "allowed@example.com")
