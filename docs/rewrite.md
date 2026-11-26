# Reescrituras de tono / Tone rewrites

## Español

Envía una intervención final a `POST /api/dictation/understand` o a la herramienta MCP `dictation_understand`. Pasa el borrador original (hasta 20.000 caracteres) en `context.draft` y di «más profesional», «más corto» o «más amable». Las intervenciones de audio pasan primero por la transcripción habitual. Con `context.edit_mode: "auto"` (predeterminado), omite `schema` para usar una orden. `"command"` admite la orden con un esquema y `"dictation"` la trata como dictado.

```json
{
  "version": "cyrano.dictation/v0",
  "text": "más corto",
  "context": {
    "draft": "Te escribo para decirte que María ha recibido 9,50 €."
  }
}
```

En una respuesta válida, `text_clean` queda vacío y `edits` propone reemplazos con posiciones Unicode sobre el borrador original. En el ejemplo anterior, el parche puede proponer `{"op":"replace","start":0,"end":28,"text":"Te informo de que "}`. Aplica los reemplazos de mayor a menor posición sobre la misma versión del borrador. La aplicación que hizo la llamada conserva el borrador y decide si aplica el parche.

El código conserva las posibles despedidas del texto libre. Si el editor dispone de una línea de despedida identificada en el borrador, puede pasar `context.draft_signoff` con `start`, `end` y `quote`. El rango señala la fórmula completa, con posiciones Unicode y sin incluir el salto de línea ni la firma. El código comprueba la cita contra esa línea exacta. El resto del borrador conserva cada carácter, incluidos nombres, cifras, importes e IBAN. La comprobación de los nombres del vocabulario, contactos y cuentas usa NFC. El borrador y las posiciones del parche conservan la representación original. Si no hay una fórmula aplicable, el modelo se abstiene, no responde o propone un cambio inválido, `edits` está vacío y `text_clean` contiene el borrador con limpieza conservadora de espacios exteriores y muletillas iniciales reconocidas. En ese caso, `text_clean` contiene la vista previa del borrador.

## English

Send a final turn to `POST /api/dictation/understand` or the `dictation_understand` MCP tool. Pass the original draft (up to 20,000 characters) in `context.draft` and say “more professional”, “shorter” or “friendlier”. Audio goes through the normal transcription path first. The default `context.edit_mode: "auto"` recognizes commands when you omit `schema`. Use `"command"` for a command with a schema or `"dictation"` for literal dictation.

A validated response has an empty `text_clean` and proposes replacements in `edits` using Unicode code point offsets in the original draft. Apply the replacements from the highest offset to the lowest over the same draft version. The caller keeps the draft and decides whether to apply the proposal.

Possible sign-offs in free text stay as written. An editor with a known sign-off line can pass `context.draft_signoff` with `start`, `end` and `quote`. Use Unicode code point offsets for the whole formula, excluding the line ending and the signature. The code checks the quote against that exact line. The rest of the draft is preserved character for character. Name checks use NFC for the vocabulary, contact list and account list. The original draft and patch offsets keep their original representation. If there is no applicable option, or the model abstains, fails to answer or proposes an invalid patch, `edits` is empty. `text_clean` previews the draft after trimming outer whitespace and recognized leading hesitation fillers.

## Contexto para una despedida / Sign-off context example

```json
{
  "draft": "Hola, Ana:\nYa he enviado el informe.\n\nUn saludo,\nLucía Ramos",
  "draft_signoff": {
    "start": 38,
    "end": 48,
    "quote": "Un saludo,"
  }
}
```

## Model contract

The app sends the family bearer and a JSON Schema to the Hub’s `POST /api/link/chat` for its configured text model. The model may select zero, one or two authorized replacements and must repeat their original span, literal quote and replacement under that schema. The app parses the raw JSON text strictly, verifies every selected replacement, and rejects the whole proposal if any replacement is invalid. `timings_ms.total` includes the time spent requesting and checking the proposal.

| Warning | Meaning |
| --- | --- |
| `rewrite_unchanged` | No authorized change was available or the model chose no change. |
| `rewrite_unavailable` | The Hub model call failed, its response envelope could not be decoded, or it returned no answer. |
| `rewrite_rejected` | The model returned malformed JSON or an unauthorized patch. |
