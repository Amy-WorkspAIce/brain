# Brain

What [Amy](https://github.com/Amy-WorkspAIce) knows about your people, projects and work, as
a map you can browse and fix. Amy fills it in as she reads the documents, sheets, slides and
notes you change, remembers what you tell her in chat, and asks about what's missing.

## Privacy first

- **Everything starts private.** A private entry is only for you, and for Amy when she's
  helping you. Make it public when you want everyone on the install to see it.
- **One brain per person**, plus **shared knowledge** for the whole install, kept by admins.
  Private shared knowledge is for Amy to use, never to show: nobody can browse it.
- Nobody can change someone else's entries. Admins can't read other people's private brains.

## Features (v0.4)

- **You** (v0.4): every brain has one entry that is its owner, marked *You* and pinned to the
  middle of the map. Your own person entry from Tasks becomes it. Facts and preferences Amy
  learns about you are linked to it (*about*), and when Amy links "me" to something, it's you.
- **Learning that checks itself** (v0.4): what a chat model wants to remember is checked in
  code. Notes about what the assistant said or what you merely asked are dropped, and kind tags
  left in titles ("Intel Arc Pro B70 (fact):") are taken out.
- **Questions from gaps** (v0.4, no AI needed): someone or a pet named in a fact about you with
  no entry of their own ("Tell me about your sister Lauren.", or one question for several:
  "Tell me about your cats, Fen and Scry."), and real people you confirmed who are linked to
  nothing, once they've been in Brain a few days.
  Answering makes or fills their entry and links it to you. Chats can leave questions too.

- **Map**: a force-directed graph of people, projects, organizations, places and more; tap a
  node to open it, drag to pan, pinch or scroll to zoom. Works on phones. Built for big brains:
  the layout runs in the background and keeps nodes where they were; busy entries get room of
  their own, so two hubs sharing one neighbour sit apart with it between them; *Find on the map* focuses
  on matches and their neighbours; opening an entry focuses on it (1 or 2 hops, or *Show
  everything*); over 300 entries the map starts as one bubble per kind. The files an entry was
  learned from show as squares; tap one to open it in its app (through Home).
- **Where it came from**: each entry lists the files and chats it was learned from. When a file
  changes, its old contribution is replaced; when a file is deleted, Brain notices and says so.
- **Search by meaning** (with an embedding model in the AI Platform, e.g. `nomic-embed-text`):
  "who handles invoices?" finds *Billing* even without the word. Without one, search uses words.
- **Duplicates**: possible duplicates are listed in Everything; merge one entry into another
  (relationships and sources move over), **relate** them instead (*A is part of B*, or
  *related*), or say they're different. Undoable. Merging an entry that comes from Tasks
  sticks: the next sync uses the entry you kept.
- **Forget everything about this**: the entry, its relationships, its questions and mentions of
  it in your other entries. Undoable.
- **Download my brain**: all your entries, relationships, sources, questions and activity as JSON
  (Settings). When an account is deleted in the hub, its brain is deleted too.
- **In Home and chat**: Home's search includes Brain (people show their Directory photo or
  face), My day shows up to two questions to answer, and a "Maybe the same" card when entries
  look like duplicates to review. Amy may ask one fitting question in a chat (AI Platform 0.27+); your answer is saved.
- **Everything**: search and filter by kind and whose knowledge (mine, shared, other people's
  public).
- **Entries** with details, kind, where they came from, and who added them (you or Amy).
- **Relationships** with a type (works on, works at, leads, reports to, part of... 20 built
  in, admins add more), notes, and since/until dates.
- **Questions** (v0.7, AMY-190): only gaps you alone can fill, whose answer Brain keeps: who
  someone is to you, what a project of yours is for, a preference, a missing relationship. Every
  question names the entry it's about. Brain turns down how-to and general-knowledge questions,
  how-does-it-work questions and a team's open decisions, questions its source already answers,
  near-duplicates, more than one open question per file or chat and more than 10 open in all;
  questions nobody answers in 30 days are skipped. Documents written by a bot or an app teach
  Brain but ask nothing. Each question shows where it came from. **Not for me** skips it and stops
  questions about the same entry and from the same file; **Skip all from…** clears a file's
  questions; **Stop asking about** mutes a topic. Open questions are checked against these
  rules every learning round (undo from Activity). Since 0.15 (AMY-259): removing, forgetting or
  merging an entry, or saying it isn't a person, closes its questions (one undo brings them
  back); no questions about people Brain only read about, bots or characters; a chat request
  ("Are you looking to add cards to …?") never becomes a question; a model's own reasoning is
  never shown as the reason.
- **Activity**: every change by you or Amy, each one undoable.
- **Settings per person**: *Learn from my work* (on by default) and *Ask before adding* (what
  Amy learns waits for you to keep it).
- **Learning from Tasks** (no AI needed): every 30 minutes Brain reads every project, its epics
  and who is assigned what. It keeps a project entry, epic entries (*part of* the project) and a
  person entry per assignee (*works on*, with what they're working on). This goes into the brain
  of each person who can see the project in Tasks, or into public shared knowledge for projects
  shared with everyone. Each pass replaces the last one, so nothing piles up. Lists (Groceries,
  Errands, your own to-dos) are skipped: their items aren't work, and a list learned as a project
  before goes on the next pass. Entries you made yourself are never changed, and once you edit an
  entry from Tasks (its title, kind or details) it's yours: later passes leave it alone.
- **Contact details live in Directory** (when Directory is installed): each person entry is linked
  to the matching contact (same name, or an email it mentions) in your own contacts or the public
  Directory, and your You entry to your own card. The entry shows their email, phone, address and
  birthday read from Directory when you open it, with Open in Directory. Details written into a
  person entry (by you, Amy or a chat) move to Directory: added to the linked contact, or to a new
  private contact of yours, and taken out of the entry. Brain asks no questions about contact
  details. Each brain only reads and changes its owner's contacts and what's public.
  A contact with a photo, or linked to a face in Immich, shows it on the entry; Directory fetches
  the face, so Brain never holds an Immich key.
- **Questions about the people in your photos** (v0.17, AMY-279): with Immich linked in the
  Admin Dashboard and connected in Directory, Brain looks at your Immich people and albums every
  few hours, through Directory as you, and asks about up to three it doesn't know: "Who is Kim?
  They're in 240 of your photos (Lisbon 2024, Christmas 2025)." with their face, "Who's this?"
  for a face nobody named that's in many photos, and "What was “Lisbon 2024”?" for a big album.
  Naming someone (or picking someone already in Brain) makes them a real person; once Directory
  has their contact, it's linked to that Immich face. Each person or album is asked about once;
  "Not someone I know" and Skip are final. Questions and faces stay in your own brain. Settings →
  *Ask about people in my photos* turns it off, and says what it would do without Immich.
- **Learning from Calendar and Games** (no AI needed): each pass asks every connected app that
  serves `GET /api/brain/context` (with its key and `X-Amy-As: <person>`) what it knows about
  that person's world. Calendar answers with meetings you have with others in the last two weeks
  and the next three (who's in them, linked to you as *meets with*); Games with what you play,
  your favourites and your backlog. Only your own events and ones you're invited to count, never
  other people's calendars. A new app plugs in by serving the same route (the contract is in
  `backend/app/context_source.py`); Brain trims what it gets, drops what looks like a secret,
  and replaces the last pass's entries, leaving ones you edited alone.
- **People you tell Brain about go to Directory** (v0.9, AMY-206): someone you add, answer a
  question about, correct, or mention in a chat is added to your contacts in Directory (tagged
  Brain) when you don't have them yet. People Brain only read about in a document aren't added
  unless you press **Add to Directory** on their entry; **Not a contact** unlinks someone and stops
  it. Undo in Activity takes the contact out again, and a contact you delete in Directory isn't
  added back.
- **Only real people are people** (v0.14, AMY-253): a name Brain reads in a document is never a
  person on its own. Milestones, versions and code words ("M3", "post()") aren't people at all;
  fictional characters are **character** entries and bots and service accounts (Tasks' bot
  accounts, "Claude-…") are **bot** entries; a name that looks like a guess at your own ("Alex J.
  Van" for alexjvan) adds to You; and any other new name is a question, "Is Pip a real person
  you know?": yes adds them, no keeps Brain from asking again. Brain never makes up surnames or
  turns a username into a full name. Only people known to be real (you added them, told Amy, or
  said yes) go to Directory.
- **People to check** on the Entries page lists people that may not be real, or may be you, with
  **It's me: merge into You**, **It's a bot**, **Not a person** and **A real person**
  (`GET /api/people/review` is the same list, and changes nothing). Each entry has **Not a
  person…** (it becomes a character, bot, thing, project or organization, or is forgotten, and
  the contact Brain added for it leaves Directory) and **Mark as a duplicate of…** (any entry, or
  You; untick "Keep what it says" when its details were made up). Removing a contact in Directory
  as **Not a person** reaches Brain too, and undo in either app undoes both.
- **Names in parts** (v0.14): a person's first, middle and last name, prefix, suffix and how to
  say them show on their entry and can be changed there; they're kept on their Directory
  contact, which is Brain's store for names and contact details (ADR-0022).
- **Talk it through with Amy** (v0.9, AMY-203/204/205): answer a question in your own words and
  Amy asks back when it's unclear ("what do you want to know?" gets a follow-up, not an entry),
  lets it go when you say you don't know, and otherwise shows what she'll save before she saves
  it; say "not quite" to change it. **Something wrong? Tell Amy** on any entry you can change does
  the same for corrections. Every change goes through the same checks as what Amy learns and is
  in Activity with Undo. **Answer again** on an answered question takes the old answer back
  (undoing what it changed, unless it changed since) and starts over; a skipped question can be
  asked again. Without the AI Platform an answer is saved as written.
- **Learning from work** (with the AI Platform and the apps connected): every 30 minutes Brain
  reads files that changed since last time, through each app's `/api/files/{id}/text`, and
  files what it finds in the brain of the person who changed them.
- **Amy's memory** (AI Platform 0.24+): Brain replaces the AI Platform's Memory. Before each
  reply, the AI Platform asks Brain what relates to the message (`/api/recall`). After it,
  Amy's learnings go to `/api/learn`. Each person's old memories are moved in once.
- **Amy's tools (MCP)** at `/mcp`: `search_brain`, `read_entry`, `remember`, `link_entries`,
  `update_entry`, `forget_entry`, `merge_entries` (into "me" too), `not_a_person`,
  `review_people`, `ask_question`. With accounts, Amy works as the person she's
  helping (a hub access token), so she sees what they'd see.
- Accounts from the hub (signed in from Home), service accounts with `brain:read` and
  `brain:write` scopes, backups. A service account the hub sends without scopes may do nothing
  (a 403 asks to update the Admin Dashboard, AMY-129).

## API

All routes need `Authorization: Bearer <key or session>`.

| Method | Path | |
|---|---|---|
| GET | `/health` | `{status, version}`, no key. |
| GET | `/api/system` | Version, AI and apps connected, who you are, counts. |
| GET | `/api/entries?q=&kind=&scope=all\|mine\|shared\|people&status=active\|proposed` | Entries you can see. |
| POST | `/api/entries` | `{title, kind, details, visibility, shared}`; the same title and kind merges. |
| GET/PATCH/DELETE | `/api/entries/{id}` | One entry with its relationships; change it; forget it. |
| POST | `/api/entries/{id}/accept` | Keep something Amy proposed. |
| POST | `/api/entries/{id}/merge` | `{into}`: merge this entry into another. |
| POST | `/api/entries/{id}/forget-everything` | Forget the entry and every mention of it. |
| GET | `/api/duplicates`; POST `/api/duplicates/dismiss` | Possible duplicates; `{a, b}` aren't. |
| POST | `/api/duplicates/relate` | `{a, b, type: part_of\|related}`: link them instead (a part of b). |
| GET | `/api/search?q=&limit=` | For Home's search: `[{id, title, kind, snippet, open, image}]`. |
| GET | `/api/entries/{id}/face/small` | A person entry's small picture, from its Directory contact. |
| GET | `/api/my-day` | Home's My day card: possible duplicates to review (AMY-236). |
| GET | `/api/me/export` | Download my brain (people only, not service keys). |
| GET | `/api/graph?scope=&kind=&near=` | `{entries, links, types, sources}`. |
| POST | `/api/links` | `{from, to, type, details, since, until}`: ids or titles. |
| PATCH/DELETE | `/api/links/{id}` | Change or remove a relationship. |
| GET/POST | `/api/link-types` | Relationship types; admins add `{label, reverse}`. |
| GET | `/api/questions?status=open\|answered\|skipped` | `{questions, muted, muted_sources}`; each question has `source`, `from` (where it came from, in words: its file or chat, the fact it was found in, or "From what Brain already knows") and, if Brain skipped it, `reason_text`. |
| POST | `/api/questions/{id}/answer`, `/skip`, `/skip-source` | `{answer}`; `{mute, not_for_me}`; skip everything from the same file or chat. |
| POST | `/api/questions/{id}/again` | Take the answer back (or un-skip) and start a talk; returns the talk with `undone` and `kept`. |
| GET | `/api/inbox` | Home's one inbox for the suite (AMY-261): the five questions Brain most wants answered per person, as notices with Answer (short text) and Skip (`POST /api/inbox/{id}/act`). Answered, skipped or closed anywhere, the notice is done. Low importance, so under the hub they wait for the daily digest unless the person wants them now. |
| GET, POST | `/api/talks?kind=question\|entry&ref=…`, `/api/talks` | The open talk about a question or entry; `{kind, ref, text}` says something to Amy → `{messages, proposal: {lines}, status}`. |
| POST | `/api/talks/{id}/save`, `/drop` | Save what Amy proposed (→ `changes`), or stop without saving. |
| POST, DELETE | `/api/entries/{id}/contact` | Add this person to Directory (or link the matching contact); not a contact: unlink and don't add again. |
| PATCH | `/api/entries/{id}/contact` | `{names, name, name_auto}`: change the person's name parts on their Directory contact. |
| POST | `/api/entries/{id}/merge` | `{into, keep_details, also_called}`: mark as a duplicate of `into` (an id, or "me"). |
| POST | `/api/entries/{id}/not-a-person`, `/real-person` | `{kind}` (or none: forget it); confirm a person Brain only read about. |
| GET | `/api/people/review` | People that may not be people, or may be you, with `why` and `suggest`. |
| PUT | `/api/sources/muted` | `{kind: source\|entry, ref, muted}`: ask again about an entry or from a file. |
| PUT | `/api/topics/muted` | `{topic, muted}`. |
| POST | `/api/recall` | `{query, limit}` → `{entries, total, kinds, question}`: what Amy should know for a message (includes private shared knowledge, marked `background`). |
| POST | `/api/learn` | `{add, update, forget, links, answered, questions, source}`: what Amy learned in a chat → `{changes}`. Link ends "me"/"you" are the person's You entry; `questions` (up to 3) are `{text, about, topic, why}`; `about` names the entry (or "me"). |
| POST | `/api/import/memories` | `{memories: [{text, category}]}`: the AI Platform's old Memory, moved in. |
| GET | `/api/activity` | Your changes and Amy's; `POST /api/activity/{id}/undo`. |
| GET/PUT | `/api/me/settings` | `{auto_analyze, ask_first}`. |
| GET/PUT | `/api/settings` | Admins: `{ai_model}`, analysis status. |
| GET/POST | `/api/analyze` | Admins: status, or read new work now. |
| POST | `/mcp` | MCP (Streamable HTTP, JSON responses). |

## Develop

```bash
cd backend && pip install -e ".[dev]" && ruff check . && ruff format --check . && pytest
AMY_DATA_DIR=./data AMY_API_KEY=dev AMY_STATIC_DIR=../frontend/dist uvicorn app.main:create_app --factory --port 8550
cd frontend && npm ci && npm run dev
```

The dev server proxies `/api`, `/health` and `/mcp` to port 8550. Decision: strategy AMY-124.

## License

[AGPL-3.0-or-later](LICENSE). You may self-host, modify, and redistribute it. If you
offer a modified version to users over a network, you must publish your changes.
