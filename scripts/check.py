#!/usr/bin/env python3
"""Checks every recipe and rebuilds recipes/index.json, the one file the
guide at hearaura.app/build-glasses reads.

    python3 scripts/check.py            check, and rewrite recipes/index.json
    python3 scripts/check.py --check    check only; exit 1 if anything is wrong
                                        or index.json is out of date

Run it before sending a recipe upstream. It needs nothing but Python 3.
"""
import json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATUS = ["idea", "designed", "partly built", "built"]
# "build": on the guide's "Build this" path. "concept": an R&D idea, not
# tested and not for building; the guide lists it only under R&D Concepts
# and links to docs/RD-CONCEPTS.md.
KINDS = ["build", "concept"]
CONCEPT_LABEL = "(R&D concept"
SOLDERING = ["none", "last step", "some", "yes"]
GIVES = ["captions", "see-through", "two-eye-display", "head-direction", "voice-direction", "ahead-behind", "distance", "captions-by-speaker"]
LESSONS = ["parts", "wake", "screen", "cord", "float", "plug", "look", "ears", "eye", "wear",
           "strip", "stripwake", "stripears", "striplook", "stripwear", "row", "rowwear", "rowglasses",
           "stripscreen", "striptable", "stripeyewear"]

def main():
    parts = json.loads((ROOT / "parts.json").read_text())
    problems, recipes = [], []
    for part, entry in parts.items():
        if not all(key in entry for key in ("name", "what", "price")):
            problems.append(f"parts.json: {part} needs name, what and price")
        for entry in entry.get("buy", []):
            if not entry.get("shop") or not str(entry.get("url", "")).startswith("https://"):
                problems.append(f"parts.json: {part} has a \"buy\" entry without a shop or an https link")
    for folder in sorted((ROOT / "recipes").iterdir()):
        if not folder.is_dir() or folder.name.startswith("_"):
            continue
        file = folder / "recipe.json"
        if not file.exists():
            problems.append(f"{folder.name}: no recipe.json")
            continue
        try:
            recipe = json.loads(file.read_text())
        except json.JSONDecodeError as error:
            problems.append(f"{folder.name}: recipe.json is not valid JSON ({error})")
            continue
        say = lambda text: problems.append(f"{folder.name}: {text}")
        for key in ("id", "kind", "name", "summary", "status", "by", "soldering", "gives", "parts", "optional", "lessons", "notes", "builds"):
            if key not in recipe:
                say(f"missing \"{key}\"")
        if recipe.get("id") != folder.name:
            say(f"\"id\" must be the folder name, {folder.name}")
        if recipe.get("status") not in STATUS:
            say(f"\"status\" must be one of {STATUS}")
        if recipe.get("kind") not in KINDS:
            say(f"\"kind\" must be one of {KINDS}")
        if recipe.get("kind") == "concept":
            if recipe.get("lessons"):
                say("a concept is not for building: \"lessons\" must be empty")
            if CONCEPT_LABEL not in recipe.get("name", ""):
                say(f"a concept's name must say \"{CONCEPT_LABEL})\" so nobody mistakes it for a build")
            if recipe.get("status") in ("partly built", "built"):
                say("a concept with a build report is a build: make it \"kind\": \"build\" and add its lessons")
            if recipe.get("parts") or recipe.get("optional"):
                say("a concept is text only on the guide: \"parts\" and \"optional\" must be empty "
                    "(keep its parts list in docs/rd-concepts/concept-parts.json)")
        if recipe.get("electrodes") is True:
            if recipe.get("kind") != "concept":
                say("a recipe with skin electrodes can only be a concept")
            if recipe.get("parts") or recipe.get("optional"):
                say("a skin-electrode concept is text only: \"parts\" and \"optional\" must be empty")
        elif "electrodes" in recipe:
            say("\"electrodes\" is either true or left out")
        for part in recipe.get("parts", []) + recipe.get("optional", []):
            if any(word in part for word in ("electrode", "eeg", "emg", "biopotential")):
                say(f"part \"{part}\" touches the skin: skin-electrode recipes are text-only concepts")
        if recipe.get("soldering") not in SOLDERING:
            say(f"\"soldering\" must be one of {SOLDERING}")
        for part in recipe.get("parts", []) + recipe.get("optional", []):
            if part not in parts:
                say(f"part \"{part}\" is not in parts.json (add it there)")
        for give in recipe.get("gives", []):
            if give not in GIVES:
                say(f"\"gives\" has \"{give}\"; known ones are {GIVES}")
        for lesson in recipe.get("lessons", []):
            if lesson not in LESSONS:
                say(f"lesson \"{lesson}\" is not one the guide has: {LESSONS}")
        if "works_with" in recipe and not (isinstance(recipe["works_with"], list) and recipe["works_with"]):
            say("\"works_with\" must be a list of hosts, like [\"HearAura on iPhone\"]; leave it out if any host will do")
        if recipe.get("status") == "built" and not recipe.get("builds"):
            say("status is \"built\" but \"builds\" is empty: add who built it and when")
        recipes.append(recipe)
    index = json.dumps({"parts": parts, "recipes": recipes}, indent=1, ensure_ascii=False) + "\n"
    target = ROOT / "recipes" / "index.json"
    stale = not target.exists() or target.read_text() != index
    if "--check" in sys.argv:
        if stale:
            problems.append("recipes/index.json is out of date: run python3 scripts/check.py")
    elif not problems:
        target.write_text(index)
    for line in problems:
        print("PROBLEM  " + line)
    print(f"{len(recipes)} recipes, {len(parts)} parts, {len(problems)} problems")
    sys.exit(1 if problems else 0)

if __name__ == "__main__":
    main()
