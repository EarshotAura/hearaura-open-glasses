#!/usr/bin/env python3
"""R&D concepts must never be offered as builds.

    python3 tests/test_recipes.py

A concept recipe ("kind": "concept") is not tested and not for building. The
guide at hearaura.app/build-glasses shows "Build this" only for recipes with
lessons, so a concept must have none, and must say "(R&D concept" in its
name. Recipes with skin electrodes are text-only concepts. Needs only
Python 3.
"""
import json, pathlib, shutil, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The ideas that were written down without being built or tested. Each must
# stay a concept until someone builds it and sends a build report.
CONCEPTS = {
    "single-color-xr-slim", "single-color-xr-studio", "single-color-xr-pro", "multi-color-xr-rgb",
    "workplace-construction-hardhat", "workplace-cnc-machinery-cobot", "workplace-firefighter-thermal-visor",
    "workplace-warehouse-fleet-uwb", "workplace-field-ag-lora-gnss",
    "wheelchair-multimodal-concept", "biosignal-16ch-concept",
}
ELECTRODES = {"wheelchair-multimodal-concept", "biosignal-16ch-concept"}
# Words that mark a recipe as a concept whatever its id.
CONCEPT_WORDS = ("workplace", "helmet", "hardhat", "hard-hat", "firefighter", "warehouse", "cnc",
                 "wheelchair", "neuro", "electrode", "eeg", "emg", "biosignal", "concept")


def index():
    return json.loads((ROOT / "recipes" / "index.json").read_text())


def buildable(recipe):
    """What the guide would offer under "Build this"."""
    return recipe.get("kind") != "concept" and bool(recipe.get("lessons"))


class Concepts(unittest.TestCase):
    def test_index_is_current(self):
        run = subprocess.run([sys.executable, "scripts/check.py", "--check"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_every_recipe_says_its_kind(self):
        for recipe in index()["recipes"]:
            self.assertIn(recipe.get("kind"), ("build", "concept"), recipe["id"])

    def test_known_concepts_are_not_buildable(self):
        recipes = {r["id"]: r for r in index()["recipes"]}
        for rid in CONCEPTS:
            self.assertIn(rid, recipes, f"{rid} is missing from recipes/index.json")
            self.assertEqual(recipes[rid].get("kind"), "concept", rid)
            self.assertFalse(buildable(recipes[rid]), f"{rid} is an R&D concept but the guide would offer it as a build")

    def test_no_concept_is_listed_as_buildable(self):
        for recipe in index()["recipes"]:
            text = " ".join([recipe["id"], recipe.get("name", "")]).lower()
            looks_like_concept = recipe.get("kind") == "concept" or any(w in text for w in CONCEPT_WORDS)
            if looks_like_concept:
                self.assertEqual(recipe.get("kind"), "concept", f"{recipe['id']} looks like a concept but is not marked one")
                self.assertEqual(recipe.get("lessons"), [], f"{recipe['id']} is a concept with lessons")
                self.assertIn("(R&D concept", recipe.get("name", ""), f"{recipe['id']} is a concept without the label")

    def test_electrode_concepts_are_text_only(self):
        recipes = {r["id"]: r for r in index()["recipes"]}
        for rid in ELECTRODES:
            self.assertIs(recipes[rid].get("electrodes"), True, rid)
            self.assertEqual(recipes[rid]["parts"] + recipes[rid]["optional"], [], f"{rid} lists parts")
        for part in index()["parts"]:
            self.assertFalse(any(w in part for w in ("electrode", "eeg", "emg", "biopotential")),
                             f"parts.json still sells a skin-electrode part: {part}")

    def test_every_concept_is_text_only_on_the_guide(self):
        # The guide data (recipes/index.json, served as the guide's recipes.json)
        # carries no concept parts lists; they live in docs/rd-concepts/.
        for recipe in index()["recipes"]:
            if recipe.get("kind") == "concept":
                self.assertEqual(recipe["parts"] + recipe["optional"], [], f"{recipe['id']} lists parts")

    def test_every_part_on_the_guide_belongs_to_a_build(self):
        used = set()
        for recipe in index()["recipes"]:
            if recipe.get("kind") == "build":
                used.update(recipe["parts"] + recipe["optional"])
        self.assertEqual(sorted(set(index()["parts"]) - used), [], "parts only an R&D concept uses")

    def test_concept_parts_are_kept_in_docs_with_the_label(self):
        kept = json.loads((ROOT / "docs" / "rd-concepts" / "concept-parts.json").read_text())
        self.assertIn("R&D Concepts", kept["label"])
        self.assertIn("not for building", kept["label"])
        known = set(kept["parts"]) | set(index()["parts"])
        for rid, entry in kept["recipes"].items():
            self.assertIn(rid, CONCEPTS - ELECTRODES)
            self.assertIn("(R&D concept", entry["name"])
            self.assertTrue(entry["parts"], rid)
            for part in entry["parts"] + entry["optional"]:
                self.assertIn(part, known, f"{rid}: {part} has no entry")

    def test_some_recipes_remain_buildable(self):
        self.assertGreater(sum(buildable(r) for r in index()["recipes"]), 0)


class Checker(unittest.TestCase):
    """scripts/check.py refuses a concept dressed as a build."""

    def mutate(self, rid, change):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            shutil.copytree(ROOT / "scripts", tmp / "scripts")
            shutil.copytree(ROOT / "recipes", tmp / "recipes")
            shutil.copy(ROOT / "parts.json", tmp / "parts.json")
            file = tmp / "recipes" / rid / "recipe.json"
            recipe = json.loads(file.read_text())
            change(recipe)
            file.write_text(json.dumps(recipe, indent=1))
            return subprocess.run([sys.executable, "scripts/check.py", "--check"], cwd=tmp, capture_output=True, text=True)

    def test_concept_with_lessons_is_refused(self):
        run = self.mutate("workplace-construction-hardhat", lambda r: r.update(lessons=["parts", "wake"]))
        self.assertEqual(run.returncode, 1)
        self.assertIn("a concept is not for building", run.stdout)

    def test_concept_without_label_is_refused(self):
        run = self.mutate("single-color-xr-pro", lambda r: r.update(name="Single-color glasses"))
        self.assertEqual(run.returncode, 1)
        self.assertIn("(R&D concept", run.stdout)

    def test_electrode_recipe_as_build_is_refused(self):
        run = self.mutate("wheelchair-multimodal-concept", lambda r: r.update(kind="build"))
        self.assertEqual(run.returncode, 1)
        self.assertIn("skin electrodes can only be a concept", run.stdout)

    def test_electrode_concept_with_parts_is_refused(self):
        run = self.mutate("biosignal-16ch-concept", lambda r: r.update(parts=["xiao-sense"]))
        self.assertEqual(run.returncode, 1)
        self.assertIn("text only", run.stdout)

    def test_concept_with_parts_is_refused(self):
        run = self.mutate("workplace-construction-hardhat", lambda r: r.update(parts=["bno085"]))
        self.assertEqual(run.returncode, 1)
        self.assertIn("a concept is text only", run.stdout)

    def test_missing_kind_is_refused(self):
        run = self.mutate("screen-only", lambda r: r.pop("kind"))
        self.assertEqual(run.returncode, 1)
        self.assertIn('missing "kind"', run.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
