---
title: First run — web panel
summary: Start the control panel and worker, add a storage account, and submit a job from the browser.
audience: [user]
---

## 1. Start the panel and the worker

The panel serves the UI and API. The worker runs queued jobs. You need
both:

```bash
ovid2 web                    # http://127.0.0.1:8090
ovid2 web-worker             # in a second terminal
```

On a server, run both as systemd services instead. See
[Deployment](../08-operations/deployment.md).

> [!CAUTION]
> Authentication is **off by default**: anyone who can reach the port has
> full control. Keep the default loopback bind (`127.0.0.1`), or turn on
> [SSO and roles](../08-operations/auth.md) before you expose the panel.

## 2. Add a storage account

1. Open **Connect → Storage** and click **New storage
   account**.
2. Pick a type (for example *disc* for a local folder or *snowflake* for a
   warehouse), give it a name, and fill in the endpoint fields.
3. Enter the credential in the secret fields. It goes into `secrets.d/`
   (mode 0600), and the browser never sees it again.
4. Click **Create**, then **Test**.

Connections are reusable: one account can back many addresses.

## 3. Submit a job

Open **Run → Run a pipeline**.

1. **Pipeline:** click the box, choose a type (ETL, Health, Copy …), a
   package and an engine.
2. **Input:** click the box, open your storage account and press **Use**
   next to the folder or schema to read.
3. **Output:** do the same for the place to write.
4. Below the flow, change the tables or stages if you need to.
5. When the bar at the bottom names nothing that is missing, press **Run**.

More detail: [Run a pipeline](../03-web-panel/submit.md).

## 4. Follow the run

You are now on the run's page (`/runs/<instance_id>`). It shows every table
with its stages and errors while the run works, and a link to the report of
a health run. **Run → Runs** lists every run.

## 5. Save it for next time

To repeat this job, or put it on a schedule, open **Build → Pipelines →
New pipeline**. It saves the input, the output, the engine, the tables and
what starts it. See [Scheduling](../04-running-jobs/scheduling.md).

Next: the [web panel tour](../03-web-panel/index.md) or
[Core concepts](../02-concepts/index.md).
