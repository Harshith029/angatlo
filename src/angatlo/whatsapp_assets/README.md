# Angatlo's WhatsApp picture

`angatlo-logo.svg` is Angatlo's logo, drawn for this project. It copies no one's mark and uses no font.
It shows a home food maker's jar, cream with a chilli-red lid, and a marigold label with a green check:
her label, put right. It has no words, because WhatsApp shows the name "Angatlo" beside it.

Where it is used:

- **WhatsApp profile picture.** `python -m angatlo.cli.whatsapp_profile --apply` has Edge draw it as a
  640 x 640 JPEG and uploads it. To look at the JPEG first, run it without `--apply`, with
  `--picture-out FILE`: that writes the JPEG and sends nothing. Then run `--apply`.
- **Printed guide.** `python -m angatlo.cli.whatsapp_guide` draws it in the guide's header.

WhatsApp shows the picture as a circle cut from the square. So everything that matters stays inside
the lighter circle in the middle, 248 of the square's 320 units from its centre.

Colours: deep green `#155e3b`, cream `#fbf3df`, chilli red `#c8361f`, marigold `#f4a51c`.
