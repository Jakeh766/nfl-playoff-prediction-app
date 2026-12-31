"""Check the deployed assets and script dependencies of each static page."""

import re
import unittest
from pathlib import Path


class FrontendDeploymentTests(unittest.TestCase):
    def test_page_styles_and_deferred_dependencies(self):
        root = Path(__file__).resolve().parent.parent
        frontend = root / "frontend"
        manifest = (root / "terraform/modules/app/main.tf").read_text(encoding="utf-8")
        deployed = set(re.findall(r'^\s*"([^"\n]+\.css)"\s*=\s*\{', manifest, re.M))
        used = set()
        for page in frontend.glob("*.html"):
            html = page.read_text(encoding="utf-8")
            styles = re.findall(r'<link\b[^>]*\bhref="/([^"?]+\.css)\?v=\d+"', html)
            with self.subTest(page=page.name):
                self.assertEqual(styles[0], "styles.css")
                self.assertEqual(len(styles), len(set(styles)))
                self.assertLessEqual(set(styles), deployed)
                used.update(styles)
                if page.stem in ("index", "nba", "groups", "leaderboard"):
                    self.assertLess(styles.index("bracket.css"), styles.index("public-bracket.css"))
                    self.assertIn("standings.css", styles)
                if page.stem == "picks":
                    self.assertLess(styles.index("bracket.css"), styles.index("editor.css"))
        self.assertEqual(used, {file.name for file in frontend.glob("*.css")})

        for page, scripts in {
            "picks": ["bracket", "editor-state", "seed-picker", "bracket-view", "picks", "editor-history", "bootstrap"],
            "groups": ["group-actions", "group-members", "group-settings", "groups", "bootstrap"],
            "admin-analytics": ["admin-report-data", "admin-charts", "admin-reports", "admin-analytics"],
        }.items():
            html = (frontend / f"{page}.html").read_text(encoding="utf-8")
            deferred = re.findall(r'<script src="/([^"?]+)\.js\?v=\d+" defer>', html)
            with self.subTest(page=page):
                self.assertEqual([name for name in deferred if name in scripts], scripts)

    def test_page_scripts_are_published(self):
        root = Path(__file__).resolve().parent.parent
        manifest = (root / "terraform/modules/app/main.tf").read_text()
        deployed = set(re.findall(r'^\s*"([^"\n]+\.js)"\s*=\s*\{', manifest, re.M))
        # Auth configuration is generated as its own S3 object.
        deployed.add("auth-config.js")
        for page in (root / "frontend").glob("*.html"):
            for script in re.findall(r'<script\b[^>]*\bsrc="/([^"?]+)', page.read_text()):
                with self.subTest(page=page.name, script=script):
                    self.assertIn(script, deployed)

        for script in (root / "frontend").glob("*.js"):
            for dependency in re.findall(r'(?:from\s+|import\()"\./([^"?]+\.js)"', script.read_text(encoding="utf-8")):
                with self.subTest(script=script.name, dependency=dependency):
                    self.assertIn(dependency, deployed)
        # Native relative imports cannot inherit a page's ?v= release parameter.
        for module in ("sharing.js", "share-model.js", "share-card.js"):
            self.assertIn(f'"{module}"', manifest)
        self.assertIn('"public, no-cache, must-revalidate"', manifest)


if __name__ == "__main__":
    unittest.main()
