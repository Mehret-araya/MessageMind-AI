MessageMind AI — Development Begins
Project progress
Starting Phase 0
Planning complete · Implementation not started
Phase 0 — Definitions, policy and OAuth
Start here
Phase 1 — Gmail synchronization and database
Connect Gmail, store messages and build reliable synchronization.
Phase 2 — Evaluation datasets
Create and label your development and evaluation datasets.
Phase 3 — Rules + LLM
Build and evaluate the AI classification pipeline.
Phase 4 — State model and dashboard
Build the urgency engine and React interface.
Phase 5 — Personalization
Experiment with retrieval-based personalization.
Step 1 — Settle the seven decisions
Your roadmap explicitly lists seven decisions that must be settled before Phase 1. Let's make these decisions first.
Here are my recommended starting choices:
Decision
My recommendation
LLM
External API initially, behind a provider-independent interface
Monthly budget
$5 maximum initially; enforce a hard spending limit
Gmail backfill
90 days
VIP senders
Important university, internship, work and personal contacts
Notifications
Dashboard first; add email or desktop notifications later
Email aliases
Your primary Gmail address initially
Data retention
Keep message bodies locally for the project; encrypted backups and a deletion policy
The external API recommendation is conditional: select a provider only after checking its current data retention, training and privacy terms. Never send private email to a provider whose terms you haven't reviewed.
Step 2 — Create the project workspace
On your Windows computer, create a folder:
MessageMind-AI/
│
├── docs/
│   ├── 01-project-roadmap.md
│   ├── 02-requirements.md
│   ├── 03-label-guide.md
│   ├── 04-data-dictionary.md
│   ├── 05-architecture.md
│   └── decisions/
│
├── backend/
├── frontend/
├── database/
├── evaluation/
└── README.md
For now, only create the folders and documentation files. The backend, frontend and database implementation comes later.
Save your final roadmap as docs/01-project-roadmap.md.
Step 3 — Our first actual deliverable: the label guide
Before AI can classify messages, we must define exactly what URGENT, NORMAL and LOW mean.
Here's a starting draft:
Priority
Meaning
Example
URGENT
Requires prompt attention; delay could cause a serious problem or missed deadline
University submission due tomorrow
NORMAL
Requires attention, but there is enough time
Internship application information
LOW
Informational, promotional or no meaningful action required
Newsletter or general announcement
Important: priority is not the same as unread status. An email can be read and still be urgent. This is a fundamental requirement in your roadmap.
We will also define response requirement and deadline types separately.
Pasted text(20261128-203338).txt
Step 4 — What we will complete in Phase 0
Create the label guide.
Define the five message-state dimensions.
Review Google and LLM provider privacy requirements.
Choose the LLM provider and budget.
Decide the Gmail backfill period and VIP senders.
Create the Google Cloud project and configure OAuth.
Verify that Gmail authorization works.
These are the actual Phase 0 deliverables and acceptance criteria.
Pasted text(20261128-203338).txt
Let's begin with one decision
I don't want to make assumptions about how you want to build this AI system.
Which LLM approach do you want for v1?
External LLM API (recommended starting point)
Easier to integrate, generally stronger models, but private email content is sent to a provider under its terms.
Local LLM
Runs on your computer; more control over data, but hardware requirements and model quality need consideration.
Hybrid
Local rules and preprocessing, with an external LLM for messages that need deeper understanding