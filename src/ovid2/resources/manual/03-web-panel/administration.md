---
title: Administration — users & approvals
summary: Activate users, assign roles, and handle pending approval requests.
audience: [admin]
---

These pages matter only when authentication is enabled. See
[Authentication & roles](../08-operations/auth.md).

## Users

**Admin → Users** (`/users`, needs `manage_users`) lists everybody who has
signed in: who they are, their role, their workspaces, when they were last
here, and whether they are active. New sign-ins are at the top, under
**Waiting for approval**.

| Action | Effect |
| --- | --- |
| **Give access**, with a role | the person can sign in and gets what the role allows |
| **⋯ → Make viewer**, … | changes the role from their next click on |
| **⋯ → Disable** / **Enable** | takes the access away, or gives it back, without deleting anything |

Until somebody gives access, a new person sees *Waiting for approval* after
signing in. A person whose account was switched off sees *Account
disabled*.

The last active `system_admin` can't be demoted or disabled; the panel
returns `409` so you can't lock yourself out.

Somebody new joins the `default` workspace. See
[Workspaces](workspaces.md).

### Roles and capabilities

| Capability | guest | viewer | operator | admin |
| --- | :-: | :-: | :-: | :-: |
| View CDMs, health, this manual, API docs | ✓ | ✓ | ✓ | ✓ |
| View runs and reports; use the assistant | | ✓ | ✓ | ✓ |
| View pipeline data, submit and cancel jobs | | | ✓ | ✓ |
| Manage config, secrets, users, workspaces, LLMs, settings, install | | | | ✓ |

## Approvals

Gated operations create an **approval request**. Examples are a
destructive delete, an agent asking to sample rows, and an agent
confirming an overwrite. The person who asked sees *Waiting for approval* and
the number of the request.

A `system_admin` reviews pending requests through the API:

```bash
curl -s http://127.0.0.1:8090/api/v1/approvals                 # list
curl -s -X POST http://127.0.0.1:8090/api/v1/approvals/<id>/approve
curl -s -X POST http://127.0.0.1:8090/api/v1/approvals/<id>/deny
```

Each approval is **single-use** and covers exactly the target it names. See [Approvals](../07-assistant/approvals.md).

## Recovery from the host

If nobody can sign in, an operator on the host can use these commands.
They don't need the web server to be running. The password is for the
**Emergency sign-in** under the usual buttons of the sign-in page (the
command line calls it *break-glass*):

```bash
ovid2 web grant-admin you@example.org
ovid2 web list-admins
ovid2 web set-role user@example.org viewer
ovid2 web reset-break-glass        # sealed local admin password
```
