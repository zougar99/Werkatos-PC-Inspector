# Diagnostic package manifests

Each integrated open-source tool gets one manifest here recording what the
product may call, with which arguments, and under which licence. This is the
allow-list that `backend/` adapters must match — an adapter with no manifest is a
review failure.

```json
{
  "name": "smartctl",
  "package": "smartmontools",
  "license": "GPL-2.0-only",
  "phase": 3,
  "privilege": "helper",
  "commands": [
    { "argv": ["smartctl", "-H", "-A", "-j", "{device}"],
      "args_allow": { "device": "block-device-from-inventory" } }
  ],
  "output": "json",
  "notes": "Requires the privileged helper; never invoked on a device that is not in the inventory."
}
```

Rules:

1. `argv` is a fixed array. No shell, no string interpolation of user input.
2. `args_allow` names the validation rule for each variable.
3. `privilege` is `none`, `helper` or `recovery-boot`.
4. `license` records redistribution status; `packages/licenses/` keeps the audit.
5. A tool that requires an account, a subscription, or has non-free terms is not
   integrated at all.
