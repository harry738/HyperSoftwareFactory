"""RM-108: the image carries HSF's version and commit. deploy/compose.yaml passes HSF_VERSION and HSF_REVISION as
build args and tags software-factory:<version> beside software-factory:local; deploy/Dockerfile turns them into OCI
labels, refuses a version other than factory/VERSION, and sets HSF_REVISION for factory --version without .git."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
# One instruction per entry: backslash continuations joined, comments dropped.
INSTRUCTIONS = [line.strip() for line in re.sub(r"\\\n", " ", DOCKERFILE).splitlines()
                if line.strip() and not line.strip().startswith("#")]


def final_stage():
    last = max(i for i, line in enumerate(INSTRUCTIONS) if line.startswith("FROM "))
    return INSTRUCTIONS[last:]


def test_compose_passes_the_version_and_commit_as_build_args_empty_by_default():
    args = COMPOSE["services"]["control"]["build"]["args"]
    assert args["HSF_VERSION"] == "${HSF_VERSION:-}", args
    assert args["HSF_REVISION"] == "${HSF_REVISION:-}", args


def test_compose_adds_a_version_tag_and_keeps_local():
    control = COMPOSE["services"]["control"]
    assert control["image"] == "software-factory:local", control["image"]  # the live deploy and the launcher use it
    assert control["build"]["tags"] == ["software-factory:${HSF_VERSION:-dev}"], control["build"]
    for name, service in COMPOSE["services"].items():
        assert service["image"] == "software-factory:local", (name, service["image"])
    launcher_env = dict(e.split("=", 1) for e in COMPOSE["services"]["launcher"]["environment"] if "=" in e)
    assert launcher_env["FACTORY_JOB_IMAGE"] == "software-factory:local", launcher_env


def test_the_dockerfile_declares_the_args_in_the_final_stage():
    stage = final_stage()
    assert "ARG HSF_VERSION=" in stage and "ARG HSF_REVISION=" in stage, stage


def test_the_dockerfile_labels_the_image_with_oci_labels():
    [label] = [line for line in final_stage() if line.startswith("LABEL ")]
    labels = dict(re.findall(r'(\S+)="([^"]*)"', label))
    assert labels["org.opencontainers.image.version"] == "${HSF_VERSION}", labels
    assert labels["org.opencontainers.image.revision"] == "${HSF_REVISION}", labels
    assert labels["org.opencontainers.image.title"] == "software-factory", labels
    assert labels["org.opencontainers.image.source"].startswith("https://github.com/"), labels


def test_the_image_sets_hsf_revision_after_the_arg():
    stage = final_stage()
    arg = stage.index("ARG HSF_REVISION=")
    env = [i for i, line in enumerate(stage) if line.startswith("ENV HSF_REVISION=")]
    assert env and env[0] > arg, stage
    assert stage[env[0]] == "ENV HSF_REVISION=${HSF_REVISION}", stage[env[0]]


def test_a_version_other_than_factory_version_fails_the_build():
    stage = final_stage()
    [check] = [line for line in stage if line.startswith("RUN ") and "HSF_VERSION" in line]
    assert "/opt/factory/factory/VERSION" in check and "exit 1" in check, check
    # The check reads the copied engine, so it must come after the COPY of factory/.
    copy = stage.index("COPY factory /opt/factory/factory")
    assert stage.index(check) > copy, stage


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
