# Update manifests

Phase 6. The bundle format is fixed now so that the signing and verification code
is written once:

```
werkatos-update-<version>.tar.zst
werkatos-update-<version>.manifest.json
werkatos-update-<version>.manifest.json.sig
```

`manifest.json`:

```json
{
  "format": 1,
  "version": "0.2.0",
  "channel": "stable",
  "architecture": "x86_64",
  "min_current_version": "0.1.0",
  "components": {
    "backend":  { "sha256": "…", "size": 0 },
    "frontend": { "sha256": "…", "size": 0 },
    "modules":  { "sha256": "…", "size": 0 }
  },
  "rollback_to": "0.1.0",
  "reboot_required": false
}
```

Verification order: signature over the manifest → manifest schema → component
hashes → minimum-version compatibility → staged install → health self-check →
boot entry flip. Any failure leaves the previous tree active.

The public signing key is compiled into the image. No token or private key is
ever present on the USB.
