"""Files that an earlier LAMB stored for single_file_rag. LAMB no longer adds them."""
from hashlib import sha256
import json

from lamb import attachment_text, reference_files, uploaded_files


def store(owner, name, data):
    suffix = "." + name.rsplit(".", 1)[-1].lower()
    if suffix not in reference_files.TYPES:
        (uploaded_files.ROOT / str(owner)).mkdir(parents=True, exist_ok=True)
        (uploaded_files.ROOT / str(owner) / name).write_bytes(data)
        return f"{owner}/{name}"
    text = "" if suffix in reference_files.PICTURES else attachment_text.extract(suffix[1:], data, reference_files.MAX_CHARS + 1)
    folder = reference_files.ROOT / str(owner) / name
    folder.mkdir(parents=True)
    (folder / name).write_bytes(data)
    (folder / ".source").write_text(json.dumps({"digest": sha256(data).hexdigest(), "text": text}, ensure_ascii=False), encoding="utf-8")
    return f"{owner}/sources/{name}"
