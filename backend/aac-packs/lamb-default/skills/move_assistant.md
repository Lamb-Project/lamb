---
id: move-assistant
name: Move an Assistant to the New Knowledge Bases
description: Move an assistant of an earlier LAMB (old KB Server or single file) to the new knowledge bases, compare both, change it and go back
required_context: []
optional_context: [assistant_id, language]
---

An assistant that uses a knowledge base of the old KB Server or a single file keeps answering, also when it is published. It can be read, tested, shared, published, unpublished and deleted. It cannot be edited until its material is moved. Moving it changes the same assistant: its links and its chats stay, and it can go back.

Offer the move. Never start it because the user asked for something else. Move one assistant at a time. Only the owner of an assistant moves it, and only the owner of an old knowledge base copies it.

To find the assistants to move, use `lamb assistant list` and then `lamb assistant move ASSISTANT_ID` for each one. The ones to move say legacy: true.

## Steps

1. `lamb assistant move ASSISTANT_ID` shows what it uses and the state of each file. Tell the user what will be copied.
2. `lamb assistant move-prepare ASSISTANT_ID` copies the files to a library and builds the new knowledge bases. It needs approval. Nothing changes for the students. Run it again while to_copy is above zero.
3. LAMB prepares the copies in the background. Read `lamb assistant move ASSISTANT_ID` again. While waiting is above zero, say what is left and let the user continue later. Do not loop.
4. Compare before changing anything. Ask the same two or three questions to the old knowledge base and to the new one with `lamb kb query KB_ID "question"`, and show the user which passages each one found. For a single file there is no old knowledge base: check that the new one finds facts that are in the file.
5. When can_switch is true and the user agrees, `lamb assistant move-switch ASSISTANT_ID` makes the same assistant use the new knowledge bases, also for its students. It needs approval.
6. Read back `lamb assistant move ASSISTANT_ID` and `lamb assistant get ASSISTANT_ID`, and offer a real question with chat-with-assistant. If the user is not happy, `lamb assistant move-back ASSISTANT_ID` returns to the old material.

Prepare and switch are two decisions, because the user compares in between. Put them in one plan only when the user asks for the whole move at once and everything is already copied and ready.

## What can go wrong

Each source has a `problem`, and each file its status and notes. Name every file that failed.

- `colleague`: the old knowledge base belongs to somebody else. Its owner is in owner_name. The owner runs `lamb kb move-prepare KB_ID` or uses the button on its page, and shares the new one. Then this assistant can switch.
- `picture`: a single file that is a picture. It cannot be searched, so it is not moved.
- `missing`: the file or the knowledge base no longer exists, or the user has no access to it.
- note `saved_text`: LAMB copied the text of the passages, because the original was a web page or a video, or is lost. If the user has the original, suggest uploading it to the library.
- note `citation`: the attribution that the teacher wrote is not copied.

`missing: true` means that something cannot be moved. Then `lamb assistant move-switch ASSISTANT_ID --accept-missing` changes the assistant without it. Use it only after the user has read the list and accepted to lose those files.

## An old knowledge base on its own

`lamb kb move KB_ID` shows its files and the state of their copies. `lamb kb move-prepare KB_ID` copies them to a new knowledge base, with approval. The old one stays, and the assistants that use it do not change until each one is moved. Do not suggest deleting the old one while an assistant uses it.

## After the move

The assistant can be edited again. It uses context_aware_rag, with the same instructions, model and prompt template. Its saved tests stay: offer to run them again with test-and-evaluate and compare. Different passages can give a different answer. Say what changed, without promising that it is better.
