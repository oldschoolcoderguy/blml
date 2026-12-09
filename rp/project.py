"""project.yaml — where generated output goes, so build/ can live outside Dropbox.

    build_dir:   ../build     # relative to the radioplay folder, or absolute; default "build"
    exports_dir: ../exports                  # where finished mp3/mp4 are copied; default none

Nothing else lives here: the pipeline's inputs (episodes/, takes/, sfx/, music/, refs/, shots/) stay beside
pipeline.py by name.
"""
import os
try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


def load(root):
    p = os.path.join(root, 'project.yaml')
    cfg = {}
    if yaml and os.path.exists(p):
        cfg = yaml.safe_load(open(p, encoding='utf-8')) or {}
    return cfg


def build_dir(root):
    """Absolute path of the build folder for this project root; created if missing."""
    d = load(root).get('build_dir') or 'build'
    d = os.path.abspath(os.path.join(root, os.path.expanduser(str(d))))
    os.makedirs(d, exist_ok=True)
    return d


def exports_dir(root):
    d = load(root).get('exports_dir')
    if not d:
        return None
    d = os.path.abspath(os.path.join(root, os.path.expanduser(str(d))))
    os.makedirs(d, exist_ok=True)
    return d
