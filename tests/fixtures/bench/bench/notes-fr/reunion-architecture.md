# Compte rendu — comité d'architecture du 2026-09-10

## Participants et contexte
Étaient présents l'équipe plateforme, l'équipe données, deux représentants de l'équipe produit et la responsable de la
sécurité. La réunion portait sur la feuille de route technique du prochain semestre, en particulier sur la base de
données principale, l'observabilité et la réduction des coûts d'hébergement. Le comité a rappelé que les décisions
prises en séance doivent être reportées dans le registre des décisions d'architecture dans la semaine qui suit, avec
le nom de la personne responsable et la date de revue. Plusieurs sujets de la réunion précédente restaient ouverts,
notamment la durée de conservation des journaux applicatifs et le choix d'un outil commun pour les tableaux de bord.
L'équipe produit a demandé que les migrations planifiées évitent la période de clôture comptable de fin d'année, qui
mobilise fortement les équipes finance et données. Ce point a été accepté sans discussion. Après un long échange sur
les risques de la montée de version, le comité a décidé de migrer la base de données principale vers PostgreSQL 17
en mars 2026, sous la responsabilité de l'équipe données, avec une répétition complète sur l'environnement de recette.

## Observabilité
L'équipe plateforme a présenté un état des lieux des métriques et des journaux. Les journaux applicatifs seront
conservés trente jours au lieu de quatre-vingt-dix, ce qui réduit le coût de stockage d'environ la moitié. Les traces
distribuées restent échantillonnées à dix pour cent.

## Coûts
Les instances de recette seront arrêtées automatiquement la nuit et le week-end à partir du mois prochain.
