import unittest
from html.parser import HTMLParser
from pathlib import Path


FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"


class FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.form_depth = 0
        self.controls = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "form" and attributes.get("id") == "sign-in-form":
            self.form_depth = 1
            self.controls.append((tag, attributes))
        elif self.form_depth:
            self.form_depth += tag == "form"
            if tag in {"input", "button"}:
                self.controls.append((tag, attributes))

    def handle_endtag(self, tag):
        if tag == "form" and self.form_depth:
            self.form_depth -= 1


class LoginFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shell = (FRONTEND_DIR / "shell.js").read_text(encoding="utf-8")
        cls.auth = (FRONTEND_DIR / "auth.js").read_text(encoding="utf-8")
        cls.ui = (FRONTEND_DIR / "ui.js").read_text(encoding="utf-8")
        cls.bootstrap = (FRONTEND_DIR / "bootstrap.js").read_text(encoding="utf-8")
        parser = FormParser()
        parser.feed(cls.shell)
        cls.controls = parser.controls

    def control(self, tag, control_id):
        return next(
            attributes
            for control_tag, attributes in self.controls
            if control_tag == tag and attributes.get("id") == control_id
        )

    def test_login_uses_a_real_post_form(self):
        form = self.control("form", "sign-in-form")
        self.assertEqual(form.get("method"), "post")

    def test_email_is_identified_as_the_username(self):
        email = self.control("input", "login-email")
        self.assertEqual(email.get("type"), "email")
        self.assertEqual(email.get("name"), "username")
        self.assertEqual(email.get("autocomplete"), "username")
        self.assertIn("required", email)

    def test_password_is_identified_as_the_current_password(self):
        password = self.control("input", "login-password")
        self.assertEqual(password.get("type"), "password")
        self.assertEqual(password.get("name"), "password")
        self.assertEqual(password.get("autocomplete"), "current-password")
        self.assertIn("required", password)

    def test_sign_in_is_the_form_submit_button(self):
        submit = self.control("button", "sign-in")
        self.assertEqual(submit.get("type"), "submit")

    def test_frontend_and_cognito_client_enable_the_same_password_flow(self):
        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")
        self.assertIn('AuthFlow: "USER_PASSWORD_AUTH"', self.auth)
        self.assertIn('"ALLOW_USER_PASSWORD_AUTH"', terraform)

    def test_authentication_survives_closing_the_browser(self):
        auth_storage = self.auth
        self.assertIn(
            "localStorage.setItem(AUTH_SESSION_KEY, JSON.stringify(session))",
            auth_storage,
        )
        self.assertIn("localStorage.getItem(AUTH_SESSION_KEY)", auth_storage)
        self.assertIn("localStorage.removeItem(AUTH_SESSION_KEY)", auth_storage)
        self.assertIn("sessionStorage.getItem(AUTH_SESSION_KEY)", auth_storage)
        self.assertIn("sessionStorage.removeItem(AUTH_SESSION_KEY)", auth_storage)

    def test_all_account_flows_stay_in_the_application(self):
        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")

        for operation in (
            "SignUp",
            "ConfirmSignUp",
            "ResendConfirmationCode",
            "ForgotPassword",
            "ConfirmForgotPassword",
        ):
            self.assertIn(f'requestCognito("{operation}"', self.auth)

        self.assertNotIn("aws_cognito_user_pool_domain", terraform)
        self.assertNotIn("aws_cognito_managed_login_branding", terraform)
        self.assertNotIn("allowed_oauth_flows                  =", terraform)
        self.assertNotIn("/oauth2/", self.auth)

    def test_confirmation_reuses_the_initial_password_and_closes_the_dialog(self):
        confirmation_panel = self.shell[
            self.shell.index('id="confirm-account-panel"') :
            self.shell.index('id="forgot-password-panel"')
        ]

        self.assertIn(
            'id="confirm-email" name="username" type="hidden"',
            confirmation_panel,
        )
        self.assertNotIn('for="confirm-email"', confirmation_panel)
        self.assertIn(
            "pendingAccountCredentials = { email, password };",
            self.auth,
        )
        self.assertIn(
            "await finishPasswordSignIn(credentials.email, credentials.password);",
            self.auth,
        )
        self.assertIn(
            "closeAccountModal();",
            self.auth,
        )

    def test_confirmed_account_recovery_returns_to_sign_in(self):
        self.assertIn(
            'error.code === "InvalidParameterException"',
            self.auth,
        )
        self.assertIn(
            "An account already exists for this email. Sign in, or use Forgot password",
            self.auth,
        )
        self.assertIn(
            "This account is already confirmed. Sign in, or use Forgot password",
            self.auth,
        )

    def test_unconfirmed_sign_in_points_to_resend_action(self):
        confirmation_panel = self.shell[
            self.shell.index('id="confirm-account-panel"') :
            self.shell.index('id="forgot-password-panel"')
        ]

        self.assertIn('id="resend-confirmation" type="button"', confirmation_panel)
        self.assertIn("request a new code below", confirmation_panel)
        self.assertIn("select Resend code below for a new one", self.auth)

    def test_account_modal_avoids_the_browser_top_layer(self):
        account_markup = self.shell[
            self.shell.index('id="account-dialog"') :
            self.shell.index('id="leaderboard-name-dialog"')
        ]

        self.assertIn('role="dialog"', account_markup)
        self.assertIn('aria-modal="true"', account_markup)
        self.assertIn('aria-hidden="true" hidden', account_markup)
        self.assertNotIn('<dialog class="account-dialog auth-dialog"', self.shell)
        self.assertIn('<dialog class="account-dialog" id="leaderboard-name-dialog"', self.shell)
        self.assertIn('event.key === "Escape"', self.ui)
        self.assertIn('event.key !== "Tab"', self.ui)
        self.assertIn("accountModalReturnFocus.focus()", self.ui)
        self.assertIn("setAccountModalBackgroundInert(true)", self.ui)

    def test_account_deletion_requires_confirmation_and_removes_saved_data_first(self):
        html = self.shell

        self.assertIn('id="delete-account-dialog"', html)
        self.assertIn('id="delete-account-confirmation"', html)
        self.assertIn('value !== "DELETE"', self.auth)

        delete_flow = self.auth[self.auth.index("async function submitDeleteAccount") :]
        profile_delete = delete_flow.index(
            'apiRequest("/api/profile", { method: "DELETE" })'
        )
        account_delete = delete_flow.index('requestCognito("DeleteUser"')
        self.assertLess(profile_delete, account_delete)

    def test_signed_in_card_keeps_account_details_in_account_dialog(self):
        html = self.shell

        signed_in_panel = html[
            html.index('id="signed-in-panel"') : html.index('id="auth-message"')
        ]
        account_dialog = html[
            html.index('id="account-dialog"') : html.index('id="leaderboard-name-dialog"')
        ]

        self.assertIn('id="open-prediction"', signed_in_panel)
        self.assertNotIn('id="account-email"', signed_in_panel)
        self.assertNotIn('id="change-leaderboard-name"', signed_in_panel)
        self.assertIn('id="account-email"', account_dialog)
        self.assertIn('id="change-leaderboard-name"', account_dialog)
        self.assertIn('id="delete-account"', account_dialog)

    def test_leaderboard_name_is_required_and_sent_to_the_profile_api(self):
        html = self.shell
        picks_javascript = (FRONTEND_DIR / "picks.js").read_text(encoding="utf-8")

        self.assertIn('id="leaderboard-name-form"', html)
        self.assertIn('id="leaderboard-name"', html)
        self.assertIn("apostrophes, underscores, and hyphens", self.shell)
        self.assertIn("explainNameValidation", self.bootstrap)
        self.assertIn('maxlength="24"', html)
        self.assertIn('apiRequest("/api/profile", {', self.auth)
        self.assertIn("openLeaderboardNameDialog(true);", picks_javascript)

        save_flow = picks_javascript[
            picks_javascript.index("async function savePrediction") :
        ]
        self.assertLess(
            save_flow.index("if (!allGamesPicked())"),
            save_flow.index("if (!state.leaderboardName)"),
        )

    def test_public_leaderboard_is_rendered_without_private_account_data(self):
        html = (FRONTEND_DIR / "leaderboard.html").read_text(encoding="utf-8")
        html += self.shell
        leaderboard = (FRONTEND_DIR / "leaderboard.js").read_text(encoding="utf-8")
        table = (FRONTEND_DIR / "leaderboard-table.js").read_text(encoding="utf-8")
        bracket = (FRONTEND_DIR / "public-bracket.js").read_text(encoding="utf-8")

        self.assertIn('id="leaderboard-section"', html)
        self.assertIn('id="leaderboard-body"', html)
        self.assertIn('id="public-bracket-dialog"', html)
        self.assertIn('apiRequest("/api/leaderboard")', leaderboard)
        self.assertIn("View bracket", table)
        self.assertIn("encodeURIComponent(entry.leaderboardName)", bracket)
        for script in (leaderboard, table, bracket):
            self.assertNotIn("userEmail", script)
            self.assertNotIn("profileKey", script)

        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'route_key = "GET /api/leaderboard/{leaderboardName}/bracket"',
            terraform,
        )

    def test_groups_have_a_standalone_page_and_preserve_group_forms(self):
        html = (FRONTEND_DIR / "groups.html").read_text(encoding="utf-8")
        public = (FRONTEND_DIR / "leaderboard.html").read_text(encoding="utf-8")
        self.assertIn('data-page="groups"', html)
        self.assertIn('<title>Groups | Predict Playoffs</title>', html)
        self.assertNotIn('groups-leaderboard-panel', public)
        self.assertNotIn('id="create-group"', public)
        for view in ["standings", "history"]:
            self.assertIn(f'id="group-panel-{view}"', html)
        for removed in ["members", "settings"]:
            self.assertNotIn(f'id="group-tab-{removed}"', html)
        for control in ["create-group", "join-group", "share-group-invite", "leave-group", "delete-group"]:
            self.assertIn(f'id="{control}"', html)
        self.assertIn(
            'id="group-password" name="group-password" type="password" minlength="6" maxlength="128" autocomplete="off" data-bwignore="true" data-1p-ignore data-lpignore="true" data-form-type="other" data-keeper-ignore="true"',
            self.shell,
        )
        self.assertIn('apiRequest("/api/groups", { sport })', (FRONTEND_DIR / "group-navigation.js").read_text("utf-8"))
        self.assertIn('"/api/groups/join"', (FRONTEND_DIR / "group-actions.js").read_text("utf-8"))
        self.assertIn('/leaderboard`', (FRONTEND_DIR / "groups.js").read_text("utf-8"))
        self.assertIn('path.startsWith("/api/groups")', (FRONTEND_DIR / "api.js").read_text("utf-8"))

    def test_password_fields_share_an_accessible_visibility_toggle(self):
        password_ids = (
            "login-password",
            "create-password",
            "reset-password",
            "group-password",
        )
        for password_id in password_ids:
            self.assertIn(f'id="{password_id}"', self.shell)
            self.assertIn(
                f'data-password-toggle aria-controls="{password_id}" '
                'aria-label="Show password" aria-pressed="false"',
                self.shell,
            )

        self.assertEqual(self.shell.count('class="password-toggle" type="button"'), 4)
        self.assertIn(
            'document.querySelectorAll("[data-password-toggle]")',
            self.bootstrap,
        )

    def test_homepage_exposes_group_actions_and_link_invites(self):
        home = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
        actions = (FRONTEND_DIR / "group-actions.js").read_text(encoding="utf-8")
        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")

        self.assertIn('id="home-groups"', home)
        self.assertIn('id="home-create-group"', home)
        self.assertIn('id="home-join-group"', home)
        self.assertIn('id="home-accept-invite"', home)
        self.assertLess(
            home.index('id="home-invite-callout"'),
            home.index('class="home-hero"'),
        )
        self.assertIn('document.body.classList.toggle("has-group-invite"', actions)
        self.assertIn('"Sign in to join group"', actions)
        self.assertIn('id="group-invite-dialog"', self.shell)
        leaderboard = (FRONTEND_DIR / "groups.html").read_text(
            encoding="utf-8"
        )
        self.assertIn('id="share-group-invite"', leaderboard)
        self.assertIn('apiRequest("/api/groups/join-invite"', actions)
        self.assertIn("/invite`", actions)
        self.assertIn('route_key          = "POST /api/groups/join-invite"', terraform)
        self.assertIn('route_key          = "GET /api/groups/{groupId}/invite"', terraform)
        groups_resource = 'Resource = aws_dynamodb_table.groups.arn'
        groups_resource_index = terraform.index(groups_resource)
        groups_permissions = terraform[:groups_resource_index].rsplit("{", 1)[-1]
        self.assertIn('"dynamodb:UpdateItem"', groups_permissions)

    def test_group_deletion_is_commissioner_only_and_transfer_is_separate_from_leaving(self):
        html = (FRONTEND_DIR / "groups.html").read_text(encoding="utf-8")
        groups = (FRONTEND_DIR / "groups.js").read_text(encoding="utf-8")
        settings = (FRONTEND_DIR / "group-settings.js").read_text(encoding="utf-8")
        members = (FRONTEND_DIR / "group-members.js").read_text(encoding="utf-8")
        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")

        self.assertIn('id="delete-group"', html)
        self.assertIn('id="delete-group-dialog"', self.shell)
        self.assertIn("activeGroup?.isCreator", groups)
        self.assertIn("apiRequest(`/api/groups/${encodeURIComponent(group.groupId)}`", settings)
        self.assertIn('route_key          = "DELETE /api/groups/{groupId}"', terraform)
        self.assertIn('id="leave-group"', html)
        self.assertIn('id="leave-group-dialog"', self.shell)
        self.assertIn('}/commissioner`', members)
        self.assertNotIn('id="new-commissioner-field"', self.shell)
        self.assertIn('}/membership`', members)
        self.assertIn('route_key          = "GET /api/groups/{groupId}/members"', terraform)
        self.assertIn('route_key          = "DELETE /api/groups/{groupId}/membership"', terraform)
        self.assertIn('route_key          = "POST /api/groups/{groupId}/commissioner"', terraform)

    def test_primary_features_have_clean_dedicated_pages(self):
        home = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
        picks = (FRONTEND_DIR / "picks.html").read_text(encoding="utf-8")
        leaderboard = (FRONTEND_DIR / "leaderboard.html").read_text(
            encoding="utf-8"
        )
        scoring = (FRONTEND_DIR / "scoring.html").read_text(encoding="utf-8")
        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")

        self.assertNotIn('id="predictor"', home)
        self.assertNotIn('id="leaderboard-section"', home)
        self.assertNotIn('id="scoring-section"', home)
        self.assertIn('id="predictor"', picks)
        self.assertNotIn('id="saved-section"', picks)
        self.assertNotIn('id="saved-grid"', picks)
        self.assertIn('id="bracket-share-slot"', picks)
        self.assertIn('id="leaderboard-section"', leaderboard)
        self.assertIn('id="scoring-section"', scoring)

        for route, source in (
            ("picks", "picks.html"),
            ("leaderboard", "leaderboard.html"),
            ("scoring", "scoring.html"),
        ):
            self.assertIn(f'"{route}" = {{', terraform)
            self.assertIn(f'${{var.frontend_dir}}/{source}', terraform)

    def test_auth_configuration_remains_uncached(self):
        terraform = (
            FRONTEND_DIR.parent / "terraform" / "modules" / "app" / "main.tf"
        ).read_text(encoding="utf-8")
        cache_directive = (
            'cache_control = "no-store, no-cache, must-revalidate, max-age=0"'
        )
        auth_config = terraform.split('resource "aws_s3_object" "auth_config" {', 1)[1].split('\n}', 1)[0]
        self.assertIn(cache_directive, auth_config)


if __name__ == "__main__":
    unittest.main()
