---
title: Storage & engines
summary: Create and test storage accounts, see the saved input / output locations inside them, and configure compute engines.
audience: [user, admin]
---

## Storage accounts

**Connect → Storage** (`/storage`) has two tabs: **Storage accounts** and
the saved **Locations** inside them. A row's **Test** button checks one and
puts the answer on the row; **Test all** checks every row. **⋯** holds
*Browse in Data Space* and *Delete*. Click a row to see its settings and
which pipelines use it.

### Add a storage account

1. Click **New storage account**, give it a name and choose a type.
2. Fill in where it is. The fields depend on the type:

   | Type | Typical fields |
   | --- | --- |
   | disc | `host_path` (folder on the host), optional `container_path`, `mount_mode` (`rw` / `ro`) |
   | s3 | `region`, optional `bucket_default`, endpoint for S3-compatible stores |
   | azure_blob | `account_name`, `container_default`, `endpoint_suffix` |
   | gcs | bucket, project |
   | snowflake | `account`, `user`, `role`, `warehouse`, key-pair file references |
   | databricks | host, HTTP path, catalog |
   | postgres / mssql | host, port, database, user |
   | access | `host_path` (folder holding `.accdb` / `.mdb` files) |

3. Fill in the **secret** fields (keys, passwords, tokens). They are
   written to `secrets.d/<name>.json`, mode 0600, and are never shown
   again.
4. Click **Create**, then **Test**. The test runs in a short-lived executor subprocess that
   sees only this secret.

> [!TIP]
> Use `mount_mode: ro` for disc folders that hold raw feeds. Jobs can then
> read them but never modify them.

### Locations

A **location** (an address) is a storage account plus the exact folder, or
`DATABASE/SCHEMA`, a run reads from or writes to. Ovid2 saves one by itself
when you pick a place in the location picker. The **Locations** tab
(`/addresses`) lists them. To make one with a name of your own, click **New
location**, choose the storage account and then the place.

A storage account that a location still uses cannot be deleted.

## Engines

**Connect → Engines** (`/engines`; the old `/warehouses` address
redirects) lists compute **engine**
configs. Each has a type (`pyspark`, `databricks_spark`, `snowpark` or
`duckdb`) and type-specific arguments:

| Type | Typical arguments |
| --- | --- |
| pyspark | Spark config overrides, e.g. `spark.executor.cores` |
| databricks_spark | workspace host, cluster id, secret ref |
| snowpark | `connection` (a Snowflake storage account) |
| duckdb | `threads`, `memory_limit`, `temp_directory` |

**Test** probes the engine from an executor subprocess. Engine choice is
explained in [Engines](../02-concepts/engines.md).
