# Authorization

Mascope controls access through two layers: a **global role** assigned to every user account, and **workspace membership** that determines what data each user can see and modify.

## Roles

Four roles are available, listed from least to most privileged:

| Role       | Description                                                                                    |
| ---------- | ---------------------------------------------------------------------------------------------- |
| **Guest**  | Read-only. Can view data, export spreadsheets, and use Jupyter notebooks via access tokens.    |
| **Editor** | Everything a guest can do, plus create, update, and delete data.                               |
| **Admin**  | Everything an editor can do, plus manage users (up to editor level) and workspace membership.  |
| **Owner**  | Full control. Can manage admins and owners, delete workspaces, and perform all system actions. |

Each higher role inherits all permissions of the roles below it.

The two layers are independent, and a global role does not cap the workspace roles an account may hold. An account with the global **guest** role that is an **editor** or **admin** of some workspace can create and modify data there, and the descriptions above should be read as instance-wide capability rather than as a ceiling. When auditing who can do what, read both layers — demoting someone's global role does not withdraw what their workspace memberships grant.

## Global role

Every user account has a single global role (guest, editor, admin, or owner) set at registration. The global role controls:

- **Who can log in and access the application** — all roles can.
- **User management** — admins can register and manage guests and editors; owners can manage all users including other admins and owners.
- **Shared reference data** — ionization modes, target compounds, the metadata field registry, the environment registry, and other system-wide resources. Guests can read; editors and above can create and modify. A registry field in use (an attribute template selects it, or acquisition metadata is written under it) is retired rather than deleted, and the field Mascope ships (`environment`) is neither. An environment Mascope ships is retired rather than deleted. Note that editing shared reference data is retroactive and instance-wide: changing an ionization mode changes how samples already processed under it are calibrated and matched, and flags every affected batch for recalibration or rematching — in every workspace, not only the editor's own.

  Because a mode is read instance-wide, the calibration and diagnostic collections it names must be readable by the editor setting them, and a collection an ionization mode uses cannot afterwards be narrowed into a single workspace. Otherwise one workspace's private collection would end up governing how every other workspace's samples are matched.
- **Calibration** — governed by the workspaces, not the global role. Viewing an instrument's latest calibration and its trend, and running a calibration, follow the instrument workspace; see below. A sample's own calibration, and the parameters its calibration would start from, need at least **guest** in the workspace holding the sample.

- **Instrument configurations** — governed by the instrument workspace. The peak shape and resolution function of an instrument are fitted on its files, so a whole configuration is read like the files; see below. Adding or deleting one also needs the global **editor** role.

  What a person typed, such as an ionization mode, is shared. What is computed from an instrument's files is not: **derived from files means guarded like the files**. Of an instrument whose workspace they are not in, every signed-in user can still read the name and the class (`GET /api/instruments`), and the ionization modes set up for it.

Global admins and owners also receive automatic membership in all instrument workspaces (see below).

## Two-factor authentication

Any account can turn on two-factor authentication (TOTP) from its settings: scan
a QR code with an authenticator app, then enter a code to confirm. Ten
single-use recovery codes are shown once at that point - they are the only way
back in if the phone is lost, and are not recoverable afterwards.

A deployment can also require it. Setting `mfa_required_min_role` under
`[backend]` in the config TOML names the lowest role it applies to (`admin`
covers admins and owners, `guest` covers everyone); unset, the default, requires
it of nobody. An account covered by the requirement is held at an enrolment
screen after signing in until it sets a factor up, and cannot turn it off again.

Machine accounts - the identity a paired instrument agent uploads as - are
exempt, at any role and under any setting. They never sign in at a browser:
the login route refuses them, and so does the second-factor step, so there is
no session for a factor to protect and no screen to enrol at. Counted as
covered, every one of them would read as owing an enrolment it can never
complete, and a deployment whose policy covers editors (the role machine
accounts hold) could never show as compliant. The exemption follows the account
kind, not the role: a person at editor is covered exactly as before. The users
API reports it as `mfa_exempt`, and an exempt account is never
`mfa_enrollment_required`.

Two actions ask for a current code even in an open session: generating an API
access token, and approving an agent pairing. Both hand out credentials valid
for a year that are not tied to the browser session, so a session on its own is
not enough to obtain one. Signing in or enrolling counts as presenting a code
for the next five minutes, so this rarely means entering one twice.

**If an authenticator is lost together with its recovery codes**, an
administrator clears the factor for guests and editors, and an owner for anyone
but themselves; the account then enrols again. If nobody who could do that can
sign in, the deployment operator runs `mascope prod mfa reset <email>` on the
host. Clearing a factor never reveals or changes a password.

## Workspaces

A workspace is a container that groups related data. All measurement data in Mascope lives inside a workspace:

```
Workspace → Dataset → Sample Batch → Sample Item
```

Each workspace has its own member list. A user's **workspace role** (guest, editor, admin, or owner) in a given workspace determines what they can do with the data inside it.

`GET /api/workspaces` reports this as `my_role` on each workspace, so the app can disable an action rather than offer one that would be refused. It describes membership only: a global admin also bypasses the instrument-workspace checks on raw files without holding a membership, so a check on a file-level action reads `my_role` *or* the global role. Acquisition workspaces additionally report `instrument`, naming the instrument whose raw files they hold, so a client does not have to rebuild the workspace name from a prefix to find them.

### What each workspace role can do

| Action                            | Guest | Editor | Admin | Owner |
| --------------------------------- | :---: | :----: | :---: | :---: |
| View data (spectra, peaks, etc.)  |   ✓   |   ✓    |   ✓   |   ✓   |
| Export data                       |   ✓   |   ✓    |   ✓   |   ✓   |
| View match results                |   ✓   |   ✓    |   ✓   |   ✓   |
| Rate matches                      |   ✓   |   ✓    |   ✓   |   ✓   |
| Create / edit / delete data       |       |   ✓    |   ✓   |   ✓   |
| Upload and process files          |       |   ✓    |   ✓   |   ✓   |
| Run matching                      |       |   ✓    |   ✓   |   ✓   |
| Add or remove workspace members   |       |        |   ✓   |   ✓   |
| Change member roles               |       |        |   ✓   |   ✓   |
| Edit workspace name / description |       |        |   ✓   |   ✓   |
| Delete the workspace              |       |        |       |   ✓   |

> Any member can remove **themselves** from a workspace regardless of role. Removing another member requires admin or higher.

> An instrument's system workspace is the exception to the last row: only a **global owner** may delete it (see [Instrument workspaces](#instrument-workspaces)).

> Deleting a workspace deletes its datasets and its target collections. The compounds stay, as shared reference data. The delete is refused with 409 while an ionization mode in use names one of the collections as its calibration or diagnostic collection.

### Role ceiling

When adding or updating workspace members, the assigning user can only grant roles up to their own level:

- An **admin** can assign guest, editor, or admin — but not owner.
- An **owner** can assign any role, including owner.

The ceiling also applies to the member being changed or removed: an admin cannot change the role of, or remove, a member who ranks above them. So an admin cannot demote an owner, and cannot remove one either.

The same rule applies to global user management: a global admin can register users as guests or editors, but only a global owner can create admin or owner accounts.

## Instrument workspaces

Mascope automatically creates a **system workspace** for each instrument. These workspaces are named after the instrument (e.g. _Acquisitions Vocus_) and contain the acquisition datasets where uploaded files are stored.

### How instrument workspaces are created

When a file is uploaded for an instrument that does not yet have a workspace, which takes the global **editor** role or higher, Mascope:

1. Creates a new system workspace named `Acquisitions <instrument>`.
2. Adds the uploading user as **owner**.
3. Adds all global **admins** and **owners** as members with matching roles.
4. Global guests and editors are **not** automatically added — they must be invited.

### Deleting an instrument workspace

Only a **global owner** can delete an instrument workspace. Its workspace owners and admins cannot, and neither can a global admin: they get 403. Deleting it removes the acquisition datasets every member reads and the target collections scoped to it, and its workspace owner may be no more than the first user who uploaded a file for the instrument. Its name and description cannot be edited by anyone.

Mascope deletes an instrument workspace by itself when the instrument has no files left and the workspace holds neither a dataset nor a target collection.

### Target collections in an instrument workspace

An editor of an instrument workspace may create a target collection scoped to it, as in any workspace they edit; no global role is needed. Only that workspace's members list and read the collection, and only its batches can have it attached. A global collection, one that belongs to no workspace, needs a global admin to create or edit it.

### The batches a global collection is used by

Everyone reads a global collection, and batches of any workspace may use it. Reading the collection does not show who uses it: its batch list and the count beside it cover only the batches in workspaces the user is a member of. A global admin, who manages the global collections, sees every batch, as an owner does. `GET /api/target/collections/{target_collection_id}` and `GET /api/target/associations/target_collections_in_sample_batch` both follow this rule.

Saving the batch list (`sample_batch_ids` on `PATCH /api/target/collections/{target_collection_id}`) replaces the part of it the user sees. Attaching or detaching a batch needs at least **editor** in the batch's workspace. A batch the user cannot see stays attached, and a request that names one is refused.

### Access to raw files

Access to sample files (the raw measurement data uploaded from instruments) is controlled through the instrument workspace:

- **Viewing file lists**: a user sees files from instruments whose workspace they belong to, plus any files linked to samples in their other workspaces.
- **Finding samples**: `POST /api/samples/search` and `POST /api/samples/facets` (the finder) search the acquisition record: the acquisition samples of acquisition batches in instrument workspaces. A user finds those of the instrument workspaces where they are at least **guest**; global admins and owners, and superusers, find every instrument's. Nothing from a user-created workspace is ever returned, so an analysis copy of a sample, or a sample cut by hand into a batch, is not found by anyone.
- **Building a batch from a filter**: `POST /api/sample/batches/from-filter` needs at least **editor** in the dataset's workspace, an analysis dataset that is not locked. It copies what the finder finds for the same filter, so the batch holds only samples of the instrument workspaces the builder reads. Previewing a refresh (`GET /api/sample/batches/{sample_batch_id}/refresh`) needs **guest** in the batch's workspace; refreshing it (`POST` on the same path) and editing its filter (`PUT /api/sample/batches/{sample_batch_id}/recipe`) need **editor**, on a batch that is not locked. The filter is always run over the acquisition record of the person asking, not of the person who built the batch: a refresh adds only samples the refresher can read, and a guest who reads no instrument previews nothing new.
- **Downloading files**: one file, or a chosen set of files, requires at least **guest** in each file's instrument workspace, *or* in a workspace holding a sample item that references the file. A whole batch's files (`POST /api/file/download/batch`) require at least **guest** in the batch's workspace, *or* in the instrument workspace of every file the batch's samples reference. That is the per-file rule taken for the whole batch: every file of the batch is referenced by a sample in the batch's workspace, so it is never looser. Global admins and owners pass both.
- **Listing a file's samples** (`sample_item_count` on each row of `GET /api/sample/files` and `GET /api/sample/files/recent`, and `GET /api/sample/files/{sample_file_id}/items`): only the samples in workspaces the user is a member of are counted and listed, or those of every workspace for a superuser. The count and the list always agree. Seeing a file is not enough: a global admin or owner sees every file, but is counted and shown only the samples of the workspaces they belong to. The items route itself takes the file check of the other file reads: at least **guest** in the file's instrument workspace, *or* in a workspace holding a sample item that references the file. Global admins and owners, and superusers, pass it.
- **Making a sample of a file**: `POST /api/sample/items`, `POST /api/sample/items/process` and `POST /api/sample/batches/{sample_batch_id}/import` need at least **editor** in the batch's workspace, and every file they name takes the download rule: at least **guest** in the file's instrument workspace, *or* in a workspace holding a sample item that references the file. So a member of a workspace that already holds a sample of a file may make another one, and nobody makes a sample of a file they could not read. Changing the file of a sample (`PATCH /api/sample/items/{sample_item_id}`) takes the same rule. A file id that does not exist is refused as a foreign one would be. One file the caller may not read refuses the whole import. Global admins and owners, and superusers, pass.
- **Finding the file a TOF file borrows its peak shape from** (`GET /api/instrument_configs/lender`, asked by the file converter while it converts an upload): at least **guest** in the instrument's workspace, since the answer names one of its files. An instrument with no workspace yet is let through: its first file has nothing to lend. Global admins and owners, and superusers, pass.
- **Instrument configurations** (`/api/instrument_configs`): the peak shape and resolution function fitted on a file. Global admins and owners, and superusers, pass every check here.
  - Listing an instrument's, or reading one by its id, needs at least **guest** in the instrument's workspace. A list that names no instrument holds those of the instruments the user can read.
  - Reading a file's by the file's name takes the download rule: at least **guest** in the file's instrument workspace, *or* in a workspace holding a sample item that references the file. The file converter asks this way when it detects a file's peaks again, on behalf of whoever caused it. Where the function was borrowed from another file, the answer names that file only to a user with at least **guest** in the instrument's workspace.
  - Adding one needs at least **editor** in the instrument's workspace. The file converter does so for each upload, on behalf of the uploader, so an instrument with no workspace yet is let through as its upload is.
  - Deleting one needs at least **admin** in the instrument's workspace.
- **An instrument's calibration**: its latest m/z calibration (`GET /api/calibration/mz_calibration` with an `instrument`) and its trend (`GET /api/calibration/trend`, and its export) need at least **guest** in the instrument's workspace. Global admins and owners, and superusers, pass.
- **Hearing of a new instrument**: when an instrument's first acquisitions of a year arrive, the open tabs of its workspace's members, of global admins and owners, and of superusers are told to load their list of instruments again. So are a person's own tabs when they are added to an instrument's workspace. The message names no instrument.
- **Uploading files**: requires at least **editor** in the instrument's workspace. An instrument with no workspace yet needs the global **editor** role instead: the upload creates the workspace, and the user becomes its owner. Both are checked when a resumable upload is created, before any of the file is sent, and again when it completes. Creating a file's record (`POST /api/sample/files`) takes the same rule. Global admins and owners, and superusers, pass. A paired machine's account holds the global editor role, so its agent may upload for a new instrument.
- **Acquisition metadata** (`/api/metadata/acquisition`): the values of registry fields written on a raw file, which every sample of the file reads in every batch. Writing them requires at least **editor** in the file's instrument workspace, in its strict form: an editor of a batch holding a sample of the file, with no role in the instrument workspace, reads the values and cannot change them. A bulk write needs that role for every file it names, or writes nothing. Reading requires at least **guest** in the file's instrument workspace, *or* in a workspace holding a sample item that references the file; a batch's files are read with **guest** in the batch's workspace. Global admins and owners, and superusers, pass both. These routes take a signed-in session and refuse an SDK token; the samples listing, which does take one, carries each sample's effective metadata.
- **Changing or deleting a file**: deleting it, re-processing it, detecting its peaks again and editing its record require at least **admin** in the file's instrument workspace. Processing one file (`POST /api/sample/files/{sample_file_id}/process`) and choosing its chemistry require at least **editor** there. Every sample of the file, in any workspace, sees the change, so a role in a workspace that only holds a sample of the file is not enough, its owner's included: for that workspace's members the file is read-only. They read it, download it and make samples from it. Global admins and owners, and superusers, pass.
- **Fitting instrument functions on a file** (`POST /api/instrument_configs/fit`): requires at least **admin** in the instrument workspace, as reprocessing does.
- **Running an m/z calibration**: requires at least **admin** in the instrument workspace, for the same reason as reprocessing — a calibration is written onto the file, so every sample item referencing it, in any workspace, sees the change.

The instrument role authorises the write and says nothing about the workspace the addressed batch or sample sits in, so a calibration can reach an object the caller could not have listed. The confirmation the route returns therefore names that batch or sample only when a guest-level read would have returned the name; otherwise it is left out. Note that the progress notifications the background job emits to the caller are not filtered this way.

Calibrating, changing and deleting a file all take the instrument rule in its **strict** form: there is no fallback through the workspace a sample happens to sit in. Only reading a file, and making a sample of it, has that fallback.

Fitting a calibration is separate and lighter: `POST /api/calibration/mz_fit` computes a fit and returns it without writing anything, so it needs only **editor** in the workspace holding the sample — or **admin** in that file's instrument workspace, since a caller who may write the calibration outright must be able to preview what it is about to write. Writing the fit to the file is the `mz_apply` step, which takes the instrument-workspace admin rule above.

## User-created workspaces

Users with a global role of **editor** or above can create their own workspaces. The creator automatically becomes the workspace **owner** and can then invite other users as members.

User-created workspaces are independent of instrument workspaces. They contain datasets, batches, and samples that reference the raw files stored in instrument workspaces.

## Superusers

Superuser is a special flag on a user account (not a role). Superusers bypass all workspace membership checks — they can access any workspace and any data without being an explicit member. This is intended for system administration and automated services only.

## Passwords

Passwords must be at least **12 characters**. There are no character-class rules — length is the strongest lever, and rules that demand a symbol and a digit mostly produce predictable substitutions. A password is also rejected if it appears in a bundled list of the most commonly used and breached passwords, or if it contains the account's own email address or user name.

A password an administrator issues is **temporary**. Resetting another user's password, and creating a new account, both leave that account required to choose its own password the next time it signs in — so only its holder ever knows the password in use. The account signs in with the issued password as normal and is then held at a password screen until it sets a new one.

An owner can require the same of **every** account at once, from **Manage users**. It puts every account through the current policy, whatever the reason for asking — a tightened rule, a periodic refresh, or a concern about credentials. It is not a lockout: every open session is signed out, but everyone keeps signing in with their existing password until they replace it. See [maintaining.md](maintaining.md#user-accounts) for the operator's view, including how to undo it.

## Sessions

Signing in to the web app starts a **session** that lasts seven days. It ends
early when any of these happens, and the browser is sent back to the sign-in
screen on its next request:

- **Signing out** in that browser. Every tab of the browser is signed out,
  not only the one signed out in, and a copy of its session cookie stops
  working. Sessions in other browsers carry on.
- **A password change**, by the account holder or by an administrator's reset.
  Every session the account had is ended, the one it was changed in included:
  sign in again with the new password.
- **Disabling the account.** Enabling it again does not bring old sessions
  back.
- **An owner requiring a new password of every account** (see Passwords).
  Everyone signs in again with their existing password and is then held at the
  password screen. An account that already owed a password change keeps its
  sessions, which that requirement already holds at the password screen.
- **Signing out everywhere.** Anyone can do this for their own account
  (`POST /api/users/me/sign-out-everywhere`), and an owner for any account
  (`POST /api/users/owner/{id}/sign-out-everywhere`) - for a session left open
  on a machine someone else now uses, or one that may have been stolen. The
  account can sign in again straight away; to keep someone out, disable the
  account as well.

A session started in the second before an account-wide one of these may survive
it: sessions are dated to the whole second.

The server keeps its record of signed-out sessions in Redis, and refuses every
web session while it cannot read it. An open page stays where it is and works
again once Redis answers. A page opened or reloaded meanwhile shows "Identifying
user..." and goes on by itself within seconds of that. Access tokens are not
affected.

The same holds for the live updates an open tab receives. When a session ends,
or its account is held at the password screen, that tab's live connection
stops receiving updates about workspaces and their data straight away, before
its next request: the connection stays open only to hear that the session is
over.

A session that reaches the end of its seven days signs its tabs' live
connections out at that moment, as signing out does, even in a tab nobody has
touched since.

None of this touches **access tokens** (below), which are separate credentials
with their own revocation - except a password change, which also revokes the
account's tokens.

## Access tokens

Each user can generate a personal **access token** for programmatic access (e.g. from Jupyter notebooks or the Mascope SDK). The token carries the same global role and workspace memberships as the user account. Tokens can be regenerated at any time, which invalidates the previous one. Admins and owners can also revoke tokens for other users.

A token opens only the routes that accept one, and is refused with a 401 everywhere else, whatever its user may do in the web app. How many of them depends on what the token is for:

| Token | Reaches |
| --- | --- |
| **File Agent**, on its own or inside an instrument control program | Uploading raw files, the list of raw files its account may see, the server's version, and renewing itself. No samples, batches or datasets: not to read, change or delete |
| **Any other**: Jupyter / SDK, AI Agent, TOF Agent, CSV Export Agent | Every route open to such tokens, reads and writes, within its user's roles |

The File Agent's token is kept in a settings file on the instrument PC, so it is limited to what an upload needs. That holds for a paired machine's token and for one generated by hand. To read or change data from a script on an instrument PC, give the script a personal token.

## Quick reference

| I want to …                                  | Required                                            |
| -------------------------------------------- | --------------------------------------------------- |
| View data in a workspace                     | Member of that workspace (any role)                 |
| Upload files for an instrument               | Editor in the instrument's workspace                |
| Upload the first file of a new instrument    | Global editor role or higher                        |
| Create a new workspace                       | Global editor role or higher                        |
| Add someone to a workspace                   | Admin in that workspace                             |
| Delete a workspace                           | Owner of that workspace                             |
| Register new user accounts                   | Global admin (guests/editors) or owner (any role)   |
| Manage ionization modes                      | Global editor role or higher                        |
| Add an instrument config                     | Global editor role, and editor in its workspace     |
| Delete an instrument config                  | Global editor role, and admin in its workspace      |
| Define, change or retire metadata fields     | Global editor role or higher                        |
| Define, change or retire environments        | Global editor role or higher                        |
| Write a raw file's acquisition metadata      | Editor in the file's instrument workspace           |
| Delete or re-process a raw file              | Admin in the instrument's workspace                 |
| Run calibration                              | Admin in the instrument's workspace                 |
| Create a workspace target collection         | Editor in that workspace, an instrument's included  |
| Create a global target collection            | Global admin role or higher                         |
| Access data via Jupyter / SDK                | Access token + same permissions as the user account |
