# Roadmap

Scope of this fork: **let another program hand printers to Home Assistant.**
Everything else here is upstream's work and upstream's roadmap.

## Done

- **`bambu_lab.add_printer` service** — REST-callable, so a slicer or script can
  add a printer with a long-lived token. Registered at component level so it
  exists before the first printer does.
- **Token-free discovery** — the integration listens for
  `_bambu-slicer._tcp.local.`, raises a discovery card, and imports on the
  user's confirmation. No Home Assistant credential anywhere.
- **Shared import step** — both paths end at the same `async_step_import`, so a
  printer added either way is identical to a hand-added one.
- **Cantonese translations** (`yue.json`) for every string this fork adds.
- **Tests + CI** — 25 tests, run on every push.

## Next

1. **The slicer side.** Nothing advertises `_bambu-slicer._tcp.local.` yet. The
   BambuStudio work is tracked in
   [Ding-Ding-Projects/BambuStudio#16](https://github.com/Ding-Ding-Projects/BambuStudio/issues/16).
   Until that ships, the discovery path is wired but unexercised end to end.
2. **A real end-to-end discovery run**, with a genuine broadcast and a real
   printer, replacing the mocked success path in `docs/verification.md`.
3. **Sharing-window ergonomics.** The pairing token's lifetime, and what the
   user sees when it expires mid-flow, are defined on the slicer side and should
   be agreed rather than assumed.

## Not planned

- **Cloud-mode unattended add.** Cloud sign-in is interactive by design (e-mail
  codes, 2FA). Automating around that would mean handling account credentials,
  which this fork deliberately does not do.
- **Diverging from upstream.** This fork stays a thin addition so it can track
  `greghesp/ha-bambulab`. Features that are not about unattended printer
  addition belong upstream, not here.
- **Republishing to HACS as a competing integration.** The fork exists to make a
  capability possible, not to fragment the ecosystem. The intended end state is
  upstream taking the idea.
