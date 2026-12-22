# Email setup

The workflows read newsletters from one mailbox and send files by email. An
app password opens a whole Gmail account, for reading as well as sending, and
every step of a workflow that can see one can leak it. So none of the
credentials here belong to a primary account. The primary account only
receives.

| Role | Used by | Credentials |
|---|---|---|
| Inbound: read newsletters over IMAP | `gmail-kindle.yml` | `NEWSLETTER_IMAP_USERNAME`, `NEWSLETTER_IMAP_APP_PASSWORD` |
| Outbound: send over SMTP | `gmail-kindle.yml`, `bsky-export.yml`, `kindle.yml`, `substack-kindle.yml` | `OUTBOUND_SMTP_USERNAME`, `OUTBOUND_SMTP_PASSWORD`, `OUTBOUND_FROM` |
| Recipients | the same | `AMAZON_KINDLE_ADDRESS`, `EXPORT_RECIPIENT` |

All are repository secrets, addresses included: the repository is public, and
GitHub hides only secrets in logs. The SMTP server is the repository variable
`OUTBOUND_SMTP_HOST`, `smtp.gmail.com` if unset. The connection is always TLS
on port 465.

## Accounts

**Newsletter mailbox.** A second Gmail account with 2-step verification, which
app passwords need. Give it a label `newsletters` and a filter that applies
it to incoming newsletters. A missing label fails the run.

Forward newsletters to it from the primary account rather than changing the
address on the Substack account. Substack signs people in through links sent by
email, so whoever can read that mailbox could take over the Substack account
and its paid subscriptions. For the same reason, forward only the newsletters,
not Substack's sign-in mail.

**Sender.** Either of these works without a code change:

- The newsletter account itself. `OUTBOUND_SMTP_USERNAME` and `OUTBOUND_FROM`
  are its address, and `OUTBOUND_SMTP_PASSWORD` is an app password. A separate
  app password can be revoked on its own, but has the same access.
- A transactional provider such as Resend, with a verified domain and a
  sending-only key. That key can't read any mail. For Resend, set
  `OUTBOUND_SMTP_HOST` to `smtp.resend.com`, `OUTBOUND_SMTP_USERNAME` to
  `resend`, `OUTBOUND_SMTP_PASSWORD` to the key and `OUTBOUND_FROM` to an
  address on the domain.

## Switching over from a shared primary account

The old secrets, `SMTP_USERNAME` and `GAPPPWD`, are not read any more. The new
names are different so that both sets can exist until the switch.

1. Create the accounts and add the sender to Amazon's approved senders
   (Manage Your Content and Devices → Preferences → Personal Document
   Settings).
2. Start forwarding newsletters. Wait at least 42 hours before step 5: the
   first digest reads only what has reached the new mailbox.
3. Add the secrets above.
4. Run `email-check.yml`. Before it is on `main`, open its run on the branch
   under **Actions** and choose **Re-run all jobs**. It reads the label, then
   sends made-up files to both recipients. Check that both arrive.
5. Merge, then run `bsky-export.yml` once by hand and wait for one scheduled
   newsletter digest.
6. Revoke the primary account's app password and delete `SMTP_USERNAME` and
   `GAPPPWD`.

## Bluesky raw export

For the agent that reads it:

- **Sender:** the address in `OUTBOUND_FROM`.
- **Subject:** `Bluesky raw export <start> to <end>`, in UTC, for example
  `Bluesky raw export 2026-12-17T18:00Z to 2026-12-21T06:00Z`. The email check
  sends `Bluesky raw export TEST`, which is not an export.
- **Attachment:** `bluesky-week.json`, with `window`, `covers_from` and
  `complete`.
- **Windows:** 84 hours, end to end, without overlap.
- **Backfill:** run the workflow with `as_of` set to any time after the missed
  window closed and before the next one did. Without `as_of` it sends the
  latest window, unless a green run already did.
- **Failures:** a run fails, and GitHub notifies the owner, if the window is
  empty (nothing is sent) or incomplete (the file is sent, with
  `"complete": false`).

Gmail filter for the recipient: from the sender, subject
`"Bluesky raw export"`; skip the inbox, mark as read, label `Agent/Bluesky`.

It has no schedule yet. The window has to close well before the reader needs
the file, because GitHub starts scheduled runs late. Between 29 September and
21 December 2026, the 46 scheduled runs of `gmail-kindle.yml` started 2 to 20
hours after their cron time, with a median of 6 hours:

| Head start | Runs that would have been in time |
|---|---|
| 2 h | 0 of 46 |
| 8 h | 35 of 46 |
| 14 h | 42 of 46 |
| 20 h | 46 of 46 |
