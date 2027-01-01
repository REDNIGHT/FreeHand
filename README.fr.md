[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · **Français** · [Español](README.es.md)

[Lancer cette version](#lancer-cette-version) · [Code source](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand) ·
[FreeHand Discord](https://discord.gg/FPwy4egNnw)

# Freehand · Édition REDNIGHT

Retrouvez une discussion grâce aux signets, vérifiez vos modifications dans un répertoire de travail distinct et
citez une zone précise d’une image ou une étape d’une animation.

Cette édition communautaire de Microsoft Freehand n’est pas une version officielle de Microsoft.

[Aperçu et annotation des images](#03-aperçu-et-annotation-des-images) ·
[Compétences en ligne](#05-compétences-en-ligne) ·
[Panneau des tâches](#07-panneau-des-tâches) ·
[Bot](#09-bot) ·
[Flux de travail](#10-flux-de-travail) ·
[Liste des fonctions (en chinois)](docs/local-features.md)

> **La branche par défaut est `local-dev`.** Clonez ce dépôt pour obtenir l’édition REDNIGHT.
> Certaines captures proviennent de la
> [branche de développement](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability).
> Les boutons et leur disposition peuvent varier sur la branche par défaut.

![Arborescence, chronologie et schéma SVG en cas de défaut de cache](docs/assets/rednight/conversations-en.png)

## Guide des fonctionnalités

| Fonction | Ce que vous pouvez faire |
| --- | --- |
| [01 Chronologie et signets](#01-chronologie-et-signets) | Retrouver une question ou une ligne de réponse |
| [02 Répertoires de travail et versions](#02-répertoires-de-travail-et-versions) | Choisir le sens de la fusion |
| [03 Aperçu et annotation des images](#03-aperçu-et-annotation-des-images) | Citer une zone ou une image précise |
| [04 Projets](#04-projets) | Charger les conversations, suivre les commits et gérer les règles du projet |
| [05 Compétences en ligne](#05-compétences-en-ligne) | Choisir une compétence dans une bibliothèque GitHub |
| [06 Arborescence des conversations](#06-arborescence-des-conversations) | Regrouper et citer des discussions |
| [07 Panneau des tâches](#07-panneau-des-tâches) | Transformer les documents en tâches à valider |
| [08 Tâches planifiées](#08-tâches-planifiées) | Reprendre la conversation à l’heure voulue |
| [09 Bot](#09-bot) | Attribuer une mission et une mémoire à une conversation |
| [10 Flux de travail](#10-flux-de-travail) | Exécuter les tâches dans l’ordre par répertoire |

[Autres fonctionnalités](#autres-fonctionnalités) ·
Modes de conversation · Questions de l’IA · Préfixes de branche ·
Recherche de branches et de signets · Utilisation du contexte · Seuil de compression

## 01 Chronologie et signets

**Retrouver une question ou une ligne de réponse.**

- **Amélioration** : Survolez les repères des 64 derniers échanges pour lire les questions, puis cliquez pour
  vous y rendre. La position de lecture est conservée quand vous changez de conversation.
- **Nouveauté** : Ajoutez un signet par échange. Il mémorise la ligne en cours de lecture ou, pour les autres
  échanges, la question. Un clic droit le supprime.

> **Exemple** : Gardez deux signets, l’un sur le repli vers JPEG au deuxième échange, l’autre sur les
> vérifications avant publication au cinquième.

![Deux signets dans un groupe de six échanges](docs/assets/rednight/bookmarks-en.png)

<details>
<summary>Autres vues : Aperçu de la question et retour à la réponse</summary>

![Aperçu de la question et retour à la réponse](docs/assets/rednight/timeline-en.gif)

</details>

<details>
<summary>Citer une phrase pour poser une autre question</summary>

Revenez à la réponse grâce au signet et sélectionnez une phrase. Appuyez sur Espace ou faites un clic droit et
choisissez **Ajouter une citation**. La citation s’insère à la position du curseur dans le brouillon. Seul un extrait
s’affiche, mais le message envoyé contient toute la sélection.

> **Exemple** : citez « Si le navigateur ne prend pas en charge WebP, renvoyez un JPEG. » Puis demandez :
> « Comment construire la clé de cache ? »

![Citation sur le format JPEG insérée dans le brouillon](docs/assets/rednight/excerpt-en.png)

</details>

<details>
<summary>Mesure locale : de 39,47 s à 174 ms pour ouvrir une conversation de 3 520 événements</summary>

Sur un Mac Intel avec Chrome, le test alternait entre une courte conversation et une conversation simulée contenant
1 600 appels d’outils. Le temps mesuré va du clic dans la barre latérale à la deuxième image après le rendu de
l’historique. Pour les changements répétés, le tableau donne la médiane de trois mesures.

| Mesure | Avant | Après la première optimisation |
| --- | ---: | ---: |
| Première ouverture | 39,47 s | 174 ms |
| Changement de conversation (médiane) | 40,18 s | 62,5 ms |
| Taille de la réponse initiale | 11,83 Mo | 13,16 Ko |

Un autre test, consacré à l’index incrémental, alternait entre deux conversations simulées de 50 000 événements
chacune. Sur 500 changements, la médiane était de **46,7 ms**. Ces mesures ont été prises à différents stades du
développement sur une seule machine. Elles ne garantissent pas les performances de la version actuelle ou d’un autre
ordinateur.

</details>

## 02 Répertoires de travail et versions

**Isoler les modifications et choisir le sens de la fusion.**

- **Amélioration** : Changez de répertoire sans perdre la conversation. Le panneau du dépôt réunit les
  modifications, l’historique, les branches, les dépôts distants et les répertoires de travail.
- **Nouveauté** : Créez un répertoire de travail Git ou une copie Mercurial Share par tâche. Choisissez une
  branche principale pour en récupérer les changements ou y fusionner votre travail. La sélection seule ne lance
  aucune fusion.

> **Exemple** : Testez le cache et les formats d’image séparément. Intégrez d’abord `main` dans votre branche,
> puis décidez si elle est prête à être fusionnée.

![Changement de répertoire](docs/assets/rednight/worktrees-en.png)

<details>
<summary>Autres vues : Fusion dans les deux sens · Branches Git · Branches et signets Mercurial</summary>

![Fusion dans les deux sens](docs/assets/rednight/merge-en.png)

Utilisez `git worktree list` pour lister les copies Git ou `hg root` pour situer la copie Mercurial.

![Branches Git](docs/assets/rednight/git-en.png)

![Branches et signets Mercurial](docs/assets/rednight/hg-en.png)

</details>

## 03 Aperçu et annotation des images

**Désigner une zone ou une image précise d’une animation.**

- **Amélioration** : Les réponses affichent les SVG statiques locaux pris en charge jusqu’à 2 Mo. Ouvrez la
  visionneuse pour zoomer, déplacer le dessin, changer le fond ou lire la source.
- **Nouveauté** : Faites glisser la souris avec le bouton central, ou maintenez **Alt** (**Option** sur Mac) et
  faites glisser avec le bouton gauche. Appuyez sur **Espace** ou utilisez le menu contextuel. En pause, les GIF,
  WebP animés et APNG fournissent aussi le temps et le numéro d’image dans les navigateurs compatibles.

> **Exemple** : Encadrez le cache dans le schéma et demandez comment il distingue les tailles. La citation
> contient le chemin et les coordonnées en pixels d’origine, sans joindre de copie recadrée.

![Sélection et citation d’une zone](docs/assets/rednight/annotate-en.png)

![Zone insérée dans le message](docs/assets/rednight/quote-en.png)

<details>
<summary>Autres vues : Images d’une animation et aperçu des SVG</summary>

![Pause à 1,250 s sur la deuxième image](docs/assets/rednight/region-en.png)

![Visionneuse SVG et source](docs/assets/rednight/viewer-en.png)

![Chemin dans la version amont 31462c9](docs/assets/rednight/before-en.png)

![Même SVG dans la réponse](docs/assets/rednight/after-en.png)

</details>

## 04 Projets

**Cliquez sur le nom du projet dans l’arborescence pour ouvrir son panneau à droite sans ouvrir de conversation.**

[Chargement à la demande](#chargement-à-la-demande) ·
[Statistiques des commits](#statistiques-des-commits) ·
[Mémoire et règles du projet](#mémoire-et-règles-du-projet)

### Chargement à la demande

- **Amélioration** : Dans le menu latéral, choisissez **Unload project**. Le nom du projet reste visible et
  permet d’ouvrir sa page. Aucune conversation n’est supprimée ni archivée. Les tâches planifiées continuent.
- **Nouveauté** : Cliquez sur **Unloaded** pour recharger les conversations. Ouvrir un résultat de la recherche
  globale dans ce projet le recharge aussi.

> **Exemple** : Déchargez `edge-atlas` pendant la rédaction dans `release-notes`. Rouvrez ensuite *Cache policy*
> pour retrouver votre brouillon.

| Avant le déchargement | Après le déchargement |
| --- | --- |
| ![Arbre ouvert](docs/assets/rednight/loaded-en.png) | ![Projet seul](docs/assets/rednight/unloaded-en.png) |

### Statistiques des commits

> Cette vue est disponible sur la
> [branche de développement](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability),
> mais pas encore sur la branche par défaut `local-dev`.

Dans le panneau de droite, ouvrez **Commit stats** pour consulter les commits du jour, de la semaine et du mois
pour le dépôt Git ou Mercurial local. Il n’est pas nécessaire de charger les conversations du projet.

- **Par jour ou par semaine** : chaque page présente la courbe, le total, la moyenne et le maximum sur 30 jours
  ou 12 semaines. Survolez un point pour voir la date et le nombre de commits. Les flèches donnent accès aux
  périodes précédentes.
- **Exclure les commits de fusion** : les compteurs et le graphique se mettent à jour ensemble. Dans cet exemple,
  le total sur 30 jours passe de 187 à 130.

![Commits du jour, de la semaine et du mois et évolution sur 30 jours](docs/assets/rednight/commits-day-en.png)

<details>
<summary>Voir les tendances par jour et par semaine hors fusions</summary>

![130 commits en 30 jours hors fusions](docs/assets/rednight/commits-filtered-en.png)

![Évolution sur 12 semaines hors fusions](docs/assets/rednight/commits-week-en.png)

</details>

### Mémoire et règles du projet

- **Amélioration** : Affichez et modifiez `AGENTS.md` dans le panneau des règles du projet. Consulter un autre
  fichier ne change pas les règles chargées par la conversation.
- **Nouveauté** : Activez la mémoire du projet pour partager vos notes avec toutes ses conversations dès leur
  prochain échange.

> **Exemple** : Gardez la règle sur les proportions des miniatures en mémoire et indiquez les tests avant
> publication dans le fichier de règles.

![Notes communes au projet](docs/assets/rednight/memory-en.png)

<details>
<summary>Autres vues : Aperçu du fichier de règles</summary>

![Aperçu du fichier de règles](docs/assets/rednight/rules-en.png)

</details>

## 05 Compétences en ligne

**Choisir une compétence dans une bibliothèque GitHub.**

- **Amélioration** : Les paramètres indiquent la source et le nombre de compétences de chaque bibliothèque. Vous
  pouvez la mettre à jour ou la désactiver sans la supprimer.
- **Nouveauté** : Ajoutez et activez une bibliothèque GitHub publique de confiance. Saisissez `//` pour filtrer
  les compétences par nom et consulter leur source et leur description.

> **Exemple** : Dans la bibliothèque d’exemple Edge Atlas, choisissez `//image-audit` pour vérifier les tailles
> et les formats de repli. Les suggestions dépendent des bibliothèques actives.

![Activation et mise à jour de la bibliothèque](docs/assets/rednight/library-en.png)

![Choix parmi les compétences proposées](docs/assets/rednight/skills-en.png)

## 06 Arborescence des conversations

**Regrouper les discussions et en citer une autre.**

- **Amélioration** : Faites glisser les conversations pour changer leur ordre ou leur parent. L’état des tâches
  reste visible quand le groupe est replié.
- **Nouveauté** : Réunissez des conversations sous un nœud vide. Déposez une discussion dans la zone de saisie
  pour y faire référence sans copier son historique.

> **Exemple** : Regroupez le trajet des requêtes, le cache et les formats sous la diffusion d’images. Citez la
> politique de cache dans la discussion sur les requêtes.

![Conversations parentes et enfants](docs/assets/rednight/tree-en.png)

<details>
<summary>Autres vues : Référence dans le message</summary>

![Référence dans le message](docs/assets/rednight/reference-en.png)

</details>

## 07 Panneau des tâches

**Transformer les documents en tâches à valider.**

- **Amélioration** : Triez par priorité, activité récente ou valeur et difficulté. Chaque fiche indique la
  progression et la prochaine action. Le panneau résume l’avancement global.
- **Nouveauté** : Sélectionnez plusieurs dossiers et laissez l’IA relever les nouvelles tâches. Elles restent
  dans `.tasks/` du répertoire de travail.
- **Reprise** : Sur la branche par défaut (`local-dev`), une confirmation est nécessaire. Sur la branche de
  développement, **Exécuter** ajoute les détails au brouillon sans l’envoyer ni créer de conversation enfant.

> **Exemple** : Deux tâches sur cinq sont terminées. Une attend la validation, les miniatures en sont à 65 % et
> la dernière attend le choix des navigateurs à prendre en charge.

![Progression globale et état de chaque tâche](docs/assets/rednight/tasks-en.png)

<details>
<summary>Branche par défaut : poursuivre ici ou dans une conversation enfant ?</summary>

Dans une conversation ordinaire, cliquez sur **Continuer** à côté de **Responsive thumbnails**.
Vérifiez le répertoire de travail et l’avancement. Pour discuter de cette tâche à part, cochez la case
avant de cliquer sur **Confirmer l’exécution**. Sinon, la tâche reprend dans la conversation en cours.

![Miniatures à 65 % : option de conversation enfant cochée](docs/assets/rednight/task-confirm-en.png)

</details>

## 08 Tâches planifiées

**Reprendre la conversation à l’heure voulue.**

- **Amélioration** : Fixez un délai ou une heure. La tâche conserve l’historique, le modèle et le répertoire de
  la conversation. Si celle-ci est occupée, l’occurrence est ignorée par défaut.
- **Nouveauté** : Chaque conversation peut avoir un plan. Avec votre autorisation explicite, l’IA peut programmer
  la prochaine exécution, suspendre le plan ou y mettre fin après un échange.

> **Exemple** : Demandez une vérification du rapport de charge dans 30 minutes. Si les résultats manquent, vous
> pouvez autoriser une nouvelle vérification.

![Message, heure et autorisations](docs/assets/rednight/schedule-en.png)

> **Les tâches utilisent les droits de la conversation et son répertoire de travail.** La planification nécessite
> le service local. Cliquez sur **Save and enable** pour autoriser l’envoi automatique. Les appels planifiés
> au modèle peuvent être facturés et n’ont pas de plafond quotidien spécifique. Changer de répertoire de travail
> suspend le plan.
> [Guide de planification en chinois](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 09 Bot

**Attribuer une mission et une mémoire à une conversation.**

- **Amélioration** : Activez Bot dans une conversation existante pour retrouver son rôle, ses notes et sa tâche
  périodique au même endroit. Le désactiver conserve les réglages.
- **Nouveauté** : Les critères de revue restent propres à cette conversation. Quand l’IA réorganise la mémoire,
  relisez et modifiez sa proposition avant de remplacer le texte initial.

> **Exemple** : Confiez la revue de publication au Bot. Il vérifie les tests d’expiration du cache et de repli
> vers JPEG avant de donner son avis.

![Rôle, mémoire et prochaine exécution](docs/assets/rednight/bot-en.png)

## 10 Flux de travail

Dans la barre latérale, ce panneau s’appelle **Waterfall** sur la branche par défaut et **Workflow** sur la branche
de développement.

**Exécuter les tâches dans l’ordre par répertoire.**

- **Amélioration** : Une colonne par flux affiche les phases de préparation, d’attente, d’exécution et de fin.
  Suspendez ou reprenez un flux sans toucher aux autres.
- **Nouveauté** : Associez le flux à un répertoire de travail. Si le répertoire ou la branche ne correspond plus,
  le flux s’arrête sans sauter la tâche. La mémoire reste propre à ce flux.

> **Exemple** : Dans la colonne `checks`, la mesure initiale est terminée et la simulation du retour arrière est
> en cours. Les tests de charge et de bon fonctionnement attendent.

![Workflow : trois files distinctes pour trois répertoires de travail](docs/assets/rednight/board-en.png)

<details>
<summary>Autres vues : Notes partagées dans un flux</summary>

![Notes partagées dans un flux](docs/assets/rednight/flow-notes-en.png)

</details>

## Autres fonctionnalités

Dépliez une rubrique pour voir la capture correspondante.

<details>
<summary>Modes de conversation</summary>

Choisissez le mode normal, la lecture seule ou le blocage de l’envoi. La lecture seule réduit les erreurs de
manipulation sans isoler l’environnement.

![Modes de conversation](docs/assets/rednight/modes-en.png)

</details>

<details>
<summary>Questions de l’IA</summary>

Sélectionnez une réponse ou écrivez la vôtre. Répondez à plusieurs questions l’une après l’autre.

![Questions de l’IA](docs/assets/rednight/ask-en.png)

</details>

<details>
<summary>Préfixes de branche</summary>

Choisissez `feature` dans les préfixes récents ou courants et ajoutez `image-cache` pour obtenir
`feature/image-cache`.

![Préfixes de branche](docs/assets/rednight/prefix-en.png)

</details>

<details>
<summary>Recherche de branches et de signets</summary>

Recherchez les branches Git ou, dans Mercurial, les branches nommées et les signets ensemble.

Dans la version de développement, vous pouvez activer **AI auto-commit** ici pour le répertoire de travail actuel.
La fusion automatique nécessite une autorisation distincte.

![À gauche, les branches Git ; à droite, les branches et signets Mercurial](docs/assets/rednight/picker-en.png)

</details>

<details>
<summary>Utilisation du contexte</summary>

Comparez le nombre de jetons utilisés, la fenêtre et le seuil de compression. Ici, 48 000 jetons sur 128 000 sont
utilisés (37,5 %) et le seuil vaut 80 %.

![Utilisation du contexte](docs/assets/rednight/budget-en.png)

</details>

<details>
<summary>Seuil de compression</summary>

Ce réglage ne vaut que pour cette conversation. Le seuil de 75 % est enregistré sous forme de 96 000 jetons. Le
pourcentage varie si la taille de la fenêtre change.

![Seuil de compression](docs/assets/rednight/slider-en.png)

</details>

## Lancer cette version

Installez Git et [uv](https://docs.astral.sh/uv/), puis lancez les commandes suivantes sous macOS, Linux ou WSL2 :

```bash
git clone https://github.com/REDNIGHT/FreeHand.git
cd FreeHand
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web
```

Pour utiliser l’interface en ligne de commande, remplacez la dernière ligne par `uv run --frozen freehand`.
Configurez votre modèle au premier lancement. Redéfinissez `FREEHAND_HOME` avec la même valeur dans chaque nouveau
terminal. Cette variable sépare les réglages et les conversations, **pas les fichiers du projet**. Les commandes des
conversations ordinaires ne s’exécutent pas dans un bac à sable. N’ouvrez que des projets de confiance.

L’[application de bureau](desktop/README.md) fonctionne sous macOS, Linux x64 et Windows x64 (préversion).
Pour la lancer depuis les sources, il faut aussi Node 22.12 ou plus récent et `freehand` dans le `PATH`.

**[Windows natif](docs/windows.md) (préversion 0.2.1) :** nécessite Freehand 0.2.0 ou une version ultérieure.
Installez Git for Windows et uv. Pour REDNIGHT,
lancez `.\install.ps1` dans PowerShell à la racine de ce dépôt, puis `freehand doctor` pour vérifier Git Bash.
`uv tool install --python 3.12 freehand-ai` installe la version Microsoft, **pas** celle de REDNIGHT.

L’interface Web et l’application de bureau proposent [16 langues](docs/workbench.md#interface-languages).
Dans **Paramètres → Général**, les préférences de suivi, de questions du modèle et de suggestions de questions
s’appliquent à toutes les conversations dès le tour suivant, sans modifier le résumé automatique de chacune.

Sous Windows, fermer la fenêtre masque l’application dans la zone de notification si elle est disponible.
**Ctrl+Q** vérifie qu’aucune tâche ni aucun terminal intégré n’est actif, puis enregistre les brouillons et arrête
l’application et le service local. [Guide Windows](docs/windows.md)

<details>
<summary>Fiabilité et gestion des ressources</summary>

- **Appels d’outils et récupération.** Sur `local-dev`, lors d’une modification ou d’un retour en arrière dans une
  conversation OpenAI Responses, Freehand vérifie que chaque appel a un résultat et inversement. Il refuse les
  modifications qui séparent les paires et sauvegarde les données endommagées pour limiter les erreurs HTTP 400
  à répétition. La branche de développement utilise le moteur de Microsoft : l’API du modèle valide les modifications
  sans rejet préalable en local.
- **Index de l’historique.** L’index incrémental est réutilisé sur disque et libéré en mémoire après chaque
  requête. La sortie des outils se charge par blocs à l’ouverture, sans réduire le contexte du modèle.
- **Annulation et stockage.** Revenez en arrière dans la conversation seule ou examinez les fichiers concernés.
  Les instantanés excluent les fichiers de plus de 10 MiB et les téléchargements partiels. `freehand gc --snapshots`
  affiche un aperçu ; ajoutez `--yes` pour nettoyer sans faire expirer les points encore référencés.
  [Annulation et nettoyage](docs/usage.md#undo)
- **Brouillons.** Les 40 derniers brouillons de texte modifiés sont conservés, et les pièces jointes du premier message
  restent récupérables jusqu’à confirmation de l’envoi. Une commande shell qui n’a pas démarré revient dans sa
  conversation sans écraser un brouillon plus récent.

</details>

| Branche | Rôle |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | Branche par défaut · version intégrée |
| `main` | Instantané de la version Microsoft sans les ajouts de REDNIGHT |
| `pr/729-svg-preview` | [Contribution SVG nº 758](https://github.com/microsoft/FreeHand/pull/758) |

## À propos du projet d’origine

Merci à l’équipe de Microsoft Freehand et à toutes les personnes qui y contribuent. Les captures utilisent un projet
fictif, `edge-atlas`, et des conversations simulées.

[README d’origine en français](https://github.com/microsoft/FreeHand/blob/main/README.fr.md) ·
[Documentation officielle](https://microsoft.github.io/FreeHand/) ·
[Toutes les branches](https://github.com/REDNIGHT/FreeHand/branches/all) · [Licence MIT](LICENSE)

<details>
<summary>Exécuter les benchmarks</summary>

**Pour les benchmarks, utilisez le moteur d'exécution de Freehand en mode non interactif.** Il utilise la même boucle
d'agent et le même prompt système de base que la version interactive, sans demander au modèle de décrire les commandes
à l'utilisateur. Les messages de progression et les suggestions de questions de suivi sont désactivés par défaut.

- **Benchmarks basés sur Harbor :** Utilisez l'[adaptateur Harbor](docs/benchmarks.md#using-harbor) intégré.
- **Autres frameworks d'évaluation :** Lancez le [moteur de Freehand](src/freehand/runtime/) directement dans
  l'environnement de la tâche. Avec l'API Responses par défaut, Python 3.9 ou ultérieur et sa bibliothèque standard
  suffisent.
- **Automatisation simple :** Utilisez `freehand -p` pour exécuter des tâches sans interaction avec votre configuration
  locale.

Pour l'installation et la configuration, consultez [Exécuter les benchmarks](docs/benchmarks.md).

</details>
