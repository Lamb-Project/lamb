"""Library commands, and those of the Knowledge Bases built from Library documents.

They call the same Creator routes as lamb-cli, with the user's own access.
"""
import asyncio
import re
import time
from contextlib import suppress
from urllib.parse import quote

LIBRARIES, BASES = "/creator/libraries", "/creator/knowledgebases/kb"

# key: (least arguments, most, options, policy)
COMMANDS = {
    "library.list": (0, 0, "", "auto"),
    "library.get": (1, 1, "", "auto"),
    "library.create": (1, 1, "description", "ask"),
    "library.share": (1, 1, "enable disable", "ask"),
    "library.delete": (1, 1, "", "ask"),
    "library.items": (1, 1, "status limit offset", "auto"),
    "library.item": (2, 2, "", "auto"),
    "library.figures": (2, 2, "", "auto"),
    "library.describe-figure": (3, 3, "", "ask"),
    "library.update-item": (2, 2, "title summary figure description original", "ask"),
    "library.summarize": (2, 2, "", "ask"),
    "library.delete-item": (2, 2, "", "ask"),
    "library.upload": (2, 2, "title", "ask"),
    "library.import-url": (1, 1, "url title depth", "ask"),
    "library.import-youtube": (1, 1, "url language title", "ask"),
    "kb.documents": (1, 1, "", "auto"),
    "kb.add": (2, 102, "all", "ask"),
    "kb.remove": (2, 2, "", "ask"),
    "kb.passages": (2, 2, "limit offset", "auto"),
    "kb.rebuild": (1, 1, "passage_bytes cancel", "ask"),
    "kb.move": (1, 1, "", "auto"),
    "kb.move-prepare": (1, 1, "", "ask"),
    "assistant.move": (1, 1, "", "auto"),
    "assistant.move-prepare": (1, 1, "", "ask"),
    "assistant.move-switch": (1, 1, "accept_missing", "ask"),
    "assistant.move-back": (1, 1, "", "ask"),
}
CONTRACTS = {key: row[:3] for key, row in COMMANDS.items()}
POLICY = {key: row[3] for key, row in COMMANDS.items()}
DESCRIPTIONS = {
    "library.list": "List your libraries of documents and those shared with you.",
    "library.get": "Read a library and what uses it: library get LIBRARY.",
    "library.create": "Create a library: library create NAME [--description TEXT].",
    "library.share": "Change organization sharing: library share LIBRARY --enable|--disable.",
    "library.delete": "Delete a library and its documents. They stop answering in every knowledge base, and an assistant that has one as its fixed document stops working: library delete LIBRARY.",
    "library.items": "List the documents of a library and their import: library items LIBRARY [--status ready|failed] [--limit N] [--offset N].",
    "library.item": "Read the details of a document and what uses it, not its text: library item LIBRARY ITEM_ID. Read the text with document list library LIBRARY.",
    "library.figures": "List the figures of a document with the description that an assistant reads for each one: library figures LIBRARY ITEM_ID. A figure without a description is left out. service names the model that can describe them, and is null when the administrator has not chosen one.",
    "library.describe-figure": "Send one figure to the organization's model for figures and read the description it suggests: library describe-figure LIBRARY ITEM_ID NAME. Nothing is saved. Show it to the user, and save what they accept with library update-item.",
    "library.summarize": "Ask the organization's fast model for a new summary of a document: library summarize LIBRARY ITEM_ID. It works only if the administrator allows it. Read the result with library item.",
    "library.update-item": "Correct the title or the summary of a document, or what an assistant reads for one figure: library update-item LIBRARY ITEM_ID [--title TEXT] [--summary TEXT] [--figure NAME --description TEXT]. An empty description leaves the figure out and --original brings back the one of the import. The knowledge bases that use the document are updated by themselves.",
    "library.delete-item": "Delete a document. It stops answering in every knowledge base, and an assistant that has it as its fixed document stops working: library delete-item LIBRARY ITEM_ID.",
    "library.upload": "Import a file that the user attached with lamb aac attach, by the reference in their message: library upload LIBRARY REFERENCE --title TEXT. It reaches no other file.",
    "library.import-url": "Import a web page into a library: library import-url LIBRARY --url URL [--title TEXT] [--depth N].",
    "library.import-youtube": "Import a video transcript into a library: library import-youtube LIBRARY --url URL [--language en] [--title TEXT].",
    "kb.documents": "List the documents of a knowledge base, their state and any problem: kb documents KB_ID.",
    "kb.add": "Add library documents to a knowledge base: kb add KB_ID LIBRARY ITEM_ID... or --all. LAMB prepares them in the background, so check kb documents before relying on them.",
    "kb.remove": "Remove a document from a knowledge base. It stays in its library: kb remove KB_ID ITEM_ID.",
    "kb.passages": "Show how a document was cut into passages: kb passages KB_ID ITEM_ID [--limit N] [--offset N].",
    "kb.rebuild": "Prepare a knowledge base again with the organization's current embedding model: kb rebuild KB_ID [--passage-bytes N]. It answers as before until that ends. --cancel stops it.",
    "kb.move": "See the files of a knowledge base of the old KB Server and the state of their copies: kb move KB_ID.",
    "kb.move-prepare": "Copy those files to a library and build a new knowledge base from them: kb move-prepare KB_ID. The old one stays.",
    "assistant.move": "See what an assistant uses from the old KB Server or as a single file, and whether its new knowledge bases are ready: assistant move ASSISTANT_ID.",
    "assistant.move-prepare": "Copy that material to a library and build the new knowledge bases: assistant move-prepare ASSISTANT_ID. Nothing changes for the students. Run it again while to_copy is above zero.",
    "assistant.move-switch": "The same assistant searches the new knowledge bases from now on, also for its students: assistant move-switch ASSISTANT_ID. --accept-missing leaves out the files that could not be moved.",
    "assistant.move-back": "Use the old material again: assistant move-back ASSISTANT_ID.",
}


# What lamb aac attach returns. Anything else would be a path on some computer.
ATTACHED = re.compile(r"[0-9]+/aac_[0-9a-f]{32}\.(?:txt|md|json|pdf)")
NUMBERS = {"limit": 1, "offset": 0, "depth": 0, "passage_bytes": 1}


def number(options, name, default=None):
    if name not in options:
        return default
    value = str(options[name])
    if not re.fullmatch(r"[0-9]{1,9}", value) or int(value) < NUMBERS[name]:
        raise ValueError(f"--{name.replace('_', '-')} must be a whole number from {NUMBERS[name]}")
    return int(value)


def chosen(options, name):
    return options.get(name) in (True, "true")


def validate(key, args, options):
    """What can be refused before asking anybody."""
    if key == "library.upload":
        if not ATTACHED.fullmatch(args[1]):
            from .shell import FILESYSTEM_MESSAGE
            raise ValueError(FILESYSTEM_MESSAGE)
        if not str(options.get("title", "")).strip():
            raise ValueError("Provide --title with the name of the file. The reference does not hold it")
    if key.startswith("library.import-") and not str(options.get("url", "")).startswith(("http://", "https://")):
        raise ValueError("Provide --url with an http or https address")
    if key == "library.update-item":
        if not {"title", "summary", "figure"} & set(options):
            raise ValueError("Provide --title, --summary, or --figure with --description")
        if ("description" in options) + chosen(options, "original") != ("figure" in options):
            raise ValueError("Provide --figure with either --description or --original")
    if key == "kb.add" and chosen(options, "all") == (len(args) > 2):
        raise ValueError("Name the documents to add, or use --all")
    for name in NUMBERS:
        number(options, name)


async def _every_item(http, library):
    found = []
    while True:
        page = await http.get(f"{LIBRARIES}/{library}/items", params={"limit": 100, "offset": len(found)})
        found += [item["id"] for item in page["items"]]
        if not page["items"] or len(found) >= page["total"]:
            return found


async def _used_by(http, root, **document):
    """What loses content if it is deleted. Only its owner can delete it, and see this."""
    try:
        return {"used_by": await http.get(root + "/uses", params=document)}
    except ValueError:
        return {}


# What a card says about the model that receives something.
RECIPIENTS = {"library.describe-figure": "figures go to", "library.summarize": "text goes to"}


async def _send(ctx, key, route):
    """Only to the model that the card named."""
    model, _, provider = (ctx.approved or {}).get(RECIPIENTS[key], "").rpartition(" (")
    try:
        return await ctx.http.post(route, **({"json": {"provider": provider[:-1], "model": model}} if model else {}))
    except ValueError as error:
        if "recipient_changed" not in str(error):
            raise
        raise ValueError("The organization uses another model now, so nothing was sent. "
                         "Propose it again: the new card shows which model receives it.") from None


async def _upload(ctx, route, reference, title):
    from lamb.aac.files import original_name, owned_file

    # Only a file of this user, whatever the model wrote.
    path = owned_file(reference, ctx.user_id)
    content = await asyncio.to_thread(path.read_bytes)
    name = original_name(path) or (title if title.lower().endswith(path.suffix) else title + path.suffix)
    return await ctx.http.post(route, files={"file": (name, content)}, data={"title": title})


async def _move(http, root, kind, action, options):
    if action == "move":
        return await http.get(root + "/move")
    step = action.removeprefix("move-")
    if step == "switch":
        return await http.post(root + "/move/switch", json={"accept_missing": chosen(options, "accept_missing")})
    route = root + "/move" if kind == "kb" else f"{root}/move/{step}"
    found, until = await http.post(route, json={}), time.monotonic() + 60
    # Each call copies for a while. One approval covers the whole copy when it is not too long.
    while found.get("to_copy") and time.monotonic() < until:
        found = await http.post(route, json={})
    return found


async def execute(ctx, key, args, options):
    from lamb.aac.resource_names import resolve

    http = ctx.http
    kind, action = key.split(".")
    if key == "library.list":
        return await http.get(LIBRARIES)
    if key == "library.create":
        return await http.post(LIBRARIES, json={
            "name": args[0], "description": options.get("description", "")})
    target = quote(await resolve(http, kind, args[0]), safe="")
    if action.startswith("move"):
        return await _move(http, f"{BASES}/{target}" if kind == "kb" else f"/creator/assistant/{target}", kind, action, options)
    item = quote(args[1], safe="") if len(args) > 1 else ""

    if kind == "library":
        root = f"{LIBRARIES}/{target}"
        if action == "get":
            return {**await http.get(root), **await _used_by(http, root)}
        if action == "share":
            from .commands import _switch
            return await http.put(root + "/share", json={"is_shared": _switch(options)})
        if action == "delete":
            return await http.delete(root)
        if action == "items":
            params = {"limit": number(options, "limit", 20), "offset": number(options, "offset", 0)}
            if "status" in options:
                params["status"] = options["status"]
            return await http.get(root + "/items", params=params)
        if action == "item":
            return {**await http.get(f"{root}/items/{item}"), **await _used_by(http, root, item_id=args[1])}
        if action == "figures":
            return await http.get(f"{root}/items/{item}/figures")
        if action == "describe-figure":
            return await _send(ctx, key, f"{root}/items/{item}/figures/{quote(args[2], safe='')}/description")
        if action == "update-item":
            body = {name: options[name] for name in ("title", "summary") if name in options}
            if "figure" in options:
                body["figures"] = {options["figure"]: options.get("description")}
            return await http.put(f"{root}/items/{item}", json=body)
        if action == "summarize":
            return await _send(ctx, key, f"{root}/items/{item}/summary")
        if action == "delete-item":
            return await http.delete(f"{root}/items/{item}")
        if action == "upload":
            return await _upload(ctx, root + "/upload", args[1], options["title"].strip())
        title = options.get("title", options["url"])
        if action == "import-url":
            depth = number(options, "depth")
            return await http.post(root + "/import-url", json={
                "url": options["url"], "plugin_name": "url_import", "title": title,
                **({"plugin_params": {"max_discovery_depth": depth}} if depth is not None else {})})
        return await http.post(root + "/import-youtube", json={
            "video_url": options["url"], "language": options.get("language", "en"),
            "plugin_name": "youtube_transcript_import", "title": title})

    root = f"{BASES}/{target}"
    if action == "documents":
        found = await http.get(root)
        if found.get("legacy"):
            return {"legacy": True, "documents": found.get("files", [])}
        return {name: found.get(name) for name in ("id", "name", "documents", "rebuild")}
    if action == "add":
        library = await resolve(http, "library", args[1])
        wanted = args[2:] or await _every_item(http, quote(library, safe=""))
        if not wanted:
            raise ValueError("That library is empty")
        for start in range(0, len(wanted), 100):
            found = await http.post(root + "/documents", json={"library_id": library, "item_ids": wanted[start:start + 100]})
        return found
    if action == "remove":
        return await http.delete(f"{root}/documents/{item}")
    if action == "passages":
        return await http.get(f"{root}/documents/{item}/passages", params={
            "limit": number(options, "limit", 20), "offset": number(options, "offset", 0)})
    if chosen(options, "cancel"):
        return await http.delete(root + "/rebuild")
    size = number(options, "passage_bytes")
    return await http.post(root + "/rebuild", json={} if size is None else {"passage_bytes": size})


async def names(http, key, args, options=None, user_id=None):
    """The names behind the IDs of a command, for the person who has to approve it."""
    kind = key.split(".")[0]
    if key == "library.create" or key == "kb.create" or not args:
        return {}
    found = {}
    options = options or {}

    async def look(route, identity, *fields):
        try:
            data = await http.get(route)
        except Exception:
            return
        name = next((data[field] for field in fields if isinstance(data, dict) and data.get(field)), None)
        if isinstance(name, str):
            found[identity] = name[:200]

    if kind == "assistant":
        document = str(options.get("fixed_document") or "")
        if document:
            await look(f"/creator/assistant/fixed-document?item_id={quote(document, safe='')}", document, "title")
        for base in filter(None, map(str.strip, str(options.get("rag_collections") or "").split(","))):
            await look(f"{BASES}/{quote(base, safe='')}", base, "name")
        return found
    library = args[0] if kind == "library" else args[1] if key == "kb.add" and len(args) > 1 else None
    if kind == "kb":
        try:
            base = await http.get(f"{BASES}/{quote(args[0], safe='')}")
            found[args[0]] = str(base["name"])[:200]
            if key == "kb.remove":
                found |= {row["item_id"]: str(row["title"])[:200] for row in base.get("documents", [])
                          if row["item_id"] == args[1]}
        except Exception:
            pass
    if library:
        root = f"{LIBRARIES}/{quote(library, safe='')}"
        await look(root, library, "name")
        if key == "library.upload":
            from lamb.aac.files import original_name, owned_file
            # The title is a proposal of the model. The name says which file it is.
            with suppress(ValueError):
                found |= {file: name for file in args[1:2] if (name := original_name(owned_file(file, user_id)))}
            return found
        for item in args[1:2] if kind == "library" else args[2:22]:
            await look(f"{root}/items/{quote(item, safe='')}", item, "title")
        if options.get("figure") and len(args) > 1:
            with suppress(Exception):
                listed = await http.get(f"{root}/items/{quote(args[1], safe='')}/figures")
                found |= {f"figure {row['name']}": row["description"] for row in listed["figures"]
                          if row["name"] == options["figure"]}
        if key in RECIPIENTS:
            with suppress(Exception):
                route = f"{root}/items/{quote(args[1], safe='')}"
                model = ((await http.get(route + "/figures"))["service"] if key == "library.describe-figure"
                         else (await http.get(route))["summary_service"])
                found[RECIPIENTS[key]] = f"{model['model']} ({model['provider']})"
        if key in ("library.delete", "library.delete-item"):
            document = {"item_id": args[1]} if key == "library.delete-item" else {}
            found |= {f"uses {args[-1]}": uses for uses in (await _used_by(http, root, **document)).values()}
    return found
