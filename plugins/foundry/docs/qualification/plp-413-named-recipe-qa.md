# PLP-413: mesure du réveil nominatif en QA jetable

Paire exacte testée : DevHub `80b4990ea6be4ae1df2f94907336c25cb23f0098` et
Foundry `ae69932fb420e0ce9c958c0268a0bd2128170e67`. Dépôts détachés, serveur
Next et PostgreSQL reprovisionnés, clic authentifié Chromium, vrai worker
Foundry et vrai journal DevHub. Port isolé sans appel à un fournisseur ou à
un modèle. La composition aval est synthétique et interdit tout merge ou
lancement réel. Ce document consigne l'observation de cette paire, pas des
commits ultérieurs.

- Worker préarmé (scan toutes les 250 ms), un seul événement natif `running`
  367 ms après réception durable de la recette.
- Worker arrêté 3 045 ms, reçu durable visible ; sans nouveau clic et sans
  signal de réveil, scan au retour et événement `running` après 396 ms,
  soit 3,442 s depuis l'acceptation. Mesures issues des horodatages PostgreSQL,
  sans durée de CI incluse.
- HEAD déplacé, révocation, anciens claim/heartbeat/append et transition
  sans reçu refusés. Le doublon n'a pas été rejoué sur cette paire exacte.

Empreintes SHA-256 des traces QA : nominal
`5d0fb02ba3dffb6921f585bcda5ca13ee68bbbe65405db3177ddeba842c8d2ef` ;
arrêt et retour
`f210a56b0eb1527725201486594e4aec8586895a8a9442b39fc06f8685c7e50b`.

Le vrai producteur d'autorité hôte, la notification/surveillance réelle et
l'exploitation d'un worker sur un hôte permanent restent PLP-433. Ce test
ne qualifie ni ce producteur, ni un déclenchement de production.
