[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · **Français** · [Español](README.es.md)

[Lancer cette version](#lancer-cette-version) · [Code source](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand · Édition REDNIGHT

Regroupez vos conversations par projet, préparez un plan et confiez sa mise en œuvre à une conversation enfant
dans un répertoire distinct. Vous pouvez voir quelles conversations utilisent chaque répertoire. Cette édition
communautaire de Microsoft Freehand n’est pas une version officielle de Microsoft.

> **La branche par défaut est `local-dev`.** Clonez ce dépôt pour obtenir l’édition REDNIGHT.

![Arborescence, chronologie et schéma SVG en cas de défaut de cache](docs/assets/rednight/conversations-en.png)

## Les nouveautés en bref

| Fonction | Ce que vous pouvez faire |
| --- | --- |
| [01 Arborescence et références](#01-arborescence-et-références) | Classer les tâches et citer une conversation |
| [02 Historique et chronologie](#02-historique-et-chronologie) | Relire les 64 derniers échanges et préparer le tri |
| [03 Répertoires de travail](#03-répertoires-de-travail) | Changer ou verrouiller le répertoire, déléguer une tâche |
| [04 Git et Mercurial](#04-git-et-mercurial) | Changer de branche ou de signet Hg et consulter l’historique |
| [05 Tâches planifiées](#05-tâches-planifiées) | Reprendre à une heure donnée ou selon l’état d’un fichier |
| [06 Aperçu des SVG](#06-aperçu-des-svg) | Agrandir un schéma, examiner le code source et télécharger l’original |

## 01 Arborescence et références

**Classez les tâches dans la barre latérale et faites glisser une conversation dans le champ de saisie pour la citer.**

<table>
<tr>
<td width="30%" valign="top"><img src="docs/assets/rednight/tree-en.png" alt="Deux arborescences dépliées"></td>
<td valign="top">

Passez de la liste (List) à l’arborescence (Tree). Ici, le sujet de la diffusion d’images (*Image delivery*)
regroupe trois conversations : *Request path*, *Cache policy* et *WebP and AVIF*. La conversation *Stale responses*
se trouve à son tour sous *Cache policy*.

Par glisser-déposer, changez l’ordre des projets ou rattachez une conversation à une autre. Freehand mémorise les
groupes repliés. Faites glisser *Cache policy* dans le champ de saisie de *Request path* pour la citer dans votre
prochain message sans copier tout l’historique.

![Référence à Cache policy dans le champ de saisie](docs/assets/rednight/reference-en.png)

</td>
</tr>
</table>

Dans Paramètres → Apparence, réglez la largeur commune des messages et du champ de saisie. Celui-ci s’agrandit à
mesure que vous écrivez. Choisissez le modèle et le niveau de raisonnement juste en dessous.

**Préparez un plan.** Envoyez [`/plan`](docs/usage.md#plan-a-task) suivi d’un objectif, par exemple « Ajouter des
tests d’expiration du cache ». Envoyez à nouveau `/plan` pour obtenir un résumé sans lancer les travaux.

## 02 Historique et chronologie

**Le fil, la chronologie et la recherche dans la conversation couvrent les 64 derniers échanges.** Les 3 derniers
se chargent en premier. Les 16 plus récents ont chacun un point. Les autres sont regroupés par 16 au maximum.
Au-delà de 64, l’horloge indique le total et la plage visible. Les échanges plus anciens restent sur le disque.

Survolez un point pour lire la question. Cliquez sur ce point ou sur une entrée d’un groupe pour afficher la
réponse. Faites défiler dans les deux sens pour charger les messages voisins. Les images et réponses qui arrivent
ne déplacent pas votre lecture. Revenez au dernier message pour suivre la réponse en cours.

![Aperçu du 18e échange sur 34, accès à la réponse et retour au dernier schéma](docs/assets/rednight/timeline-en.gif)

**La suppression est une opération distincte.** [`/trim`](docs/usage.md#trim-older-display-history) peut examiner
les échanges hors de la plage visible. Par exemple, `/trim 7d` préserve au moins les sept derniers jours.
L’analyse peut transmettre des statistiques et des extraits au modèle lors d’une requête facturée séparément.
Après vérification, répondez `取消裁剪` pour annuler ou `确认裁剪` pour supprimer définitivement les premiers échanges
proposés et les copies non référencées indiquées. Le contexte du modèle et les fichiers originaux du projet
restent intacts.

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

## 03 Répertoires de travail

**Changez de répertoire sans recommencer la conversation.** Vous pouvez ajuster la mise en cache dans `cache-policy`
et tester la conversion d’images dans `image-formats` depuis une autre conversation. Chaque copie de travail a ses
propres fichiers.

- Créez un répertoire de travail Git (*worktree*) ou une copie partagée Mercurial (*Share*). Cette opération ne
  déplace pas la conversation.
- Passez à une autre copie de travail du même dépôt en conservant l’historique de la conversation.
- Utilisez `git worktree list` pour lister les copies Git ou `hg root` pour situer la copie Mercurial.

<img src="docs/assets/rednight/worktrees-en.png" width="480" alt="Répertoires Git et boutons de sélection">

**Évitez les changements accidentels.** Sous le champ de saisie, recherchez séparément les répertoires et les
branches. Vous pouvez laisser les deux libres, verrouiller le répertoire seul ou verrouiller aussi la branche. Ce
verrou agit uniquement dans l’interface de cette conversation. Il ne réserve pas le répertoire et ne bloque pas
les commandes Bash.

**Pour confier la réalisation à une autre conversation**, utilisez
[`/worktree`](docs/usage.md#hand-off-a-task) dans le répertoire principal d’un projet de confiance. La
commande intégrée envoie les consignes à une conversation enfant dans son propre répertoire Git ou Hg Share, sans
copier l’historique, fusionner ni pousser automatiquement les modifications.

## 04 Git et Mercurial

**Changement rapide.** Cliquez sur le nom de la branche sous le champ de saisie. Dans Git, la recherche porte sur
les branches. Dans Mercurial, elle porte à la fois sur les branches nommées et les signets, distingués par leurs
icônes. À gauche, Git est sur `main`. À droite, Hg est sur `default` avec le signet actif `image-formats`.

![À gauche, les branches Git. À droite, les branches et les signets Hg](docs/assets/rednight/picker-en.png)

### Panneau de droite

**Les deux panneaux proposent cinq onglets : modifications, historique, branches, dépôts distants et répertoires de
travail.** Installez `git` ou `hg` selon le dépôt utilisé.

| Git · branches et fusions | Mercurial · signets et branches nommées |
| --- | --- |
| ![Branches Git](docs/assets/rednight/git-en.png) | ![Signets et branches Hg](docs/assets/rednight/hg-en.png) |

Les commandes s’adaptent au dépôt. Examinez les différences et l’historique, changez de branche ou gérez les signets
et les branches nommées de Mercurial. Freehand repère aussi les copies Hg Share existantes. Changer de branche sur
place et déplacer la conversation vers une autre copie de travail sont deux opérations distinctes.

Le répertoire courant apparaît en tête, les autres par ordre d’activité récente. Cliquez sur le nom d’une
conversation pour l’ouvrir. Les dates des branches et des marque-pages sont celles des commits, pas celles du
dernier changement de branche.

## 05 Tâches planifiées

**Reprenez la même conversation plus tard.** Demandez par exemple de vérifier le rapport d’un test de charge dans
30 minutes ou de résumer les modifications demain à 9 h.

Dans un projet déclaré fiable, ouvrez le panneau de planification et saisissez le message de reprise. Chaque
conversation ne peut avoir qu’un seul plan.

- **Après un délai ou à heure fixe :** la reprise conserve l’historique, le modèle et la copie de travail. Par défaut,
  si la conversation est occupée ou si une autre tâche utilise un répertoire qui recoupe le sien, l’exécution est
  ignorée pour cette fois.
- **Événements sur les fichiers (macOS uniquement) :** un script Python aux droits restreints peut vérifier
  l’existence, la taille ou la date de modification d’un fichier, sans en lire le contenu.
- **Suite confiée à l’IA :** si vous l’y autorisez, le modèle peut planifier la prochaine reprise, suspendre le plan
  ou y mettre fin. Il ne peut ni élargir ses droits ni augmenter son budget.

<img src="docs/assets/rednight/schedule-en.png" width="500" alt="Message de reprise, déclencheur et droits d’accès">

> **Vérifiez les droits avant d’enregistrer.** Pour tout nouveau plan, la case **Allow project file edits** est cochée :
> la modification des fichiers du projet est autorisée. Décochez-la pour passer en lecture seule. L’exécution sans
> surveillance n’est possible qu’après un clic sur **Save and enable** (enregistrer et activer). Les appels planifiés
> au modèle peuvent être facturés et sont limités à 30 par conversation et par jour (UTC). Changer de répertoire de
> travail suspend le plan.
> [Guide de planification en chinois](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 06 Aperçu des SVG

**Lisez un schéma dans la réponse sans le convertir en image matricielle.** Les deux captures montrent la même
réponse Markdown et le même fichier SVG local.

| Projet d’origine `31462c9` · chemin seul | Édition REDNIGHT · schéma intégré |
| --- | --- |
| ![Chemin du fichier](docs/assets/rednight/before-en.png) | ![Schéma intégré](docs/assets/rednight/after-en.png) |

Cliquez sur une miniature ou un lien vers un fichier local pour zoomer, déplacer le schéma ou l’ajuster à la fenêtre.
Choisissez un fond automatique, blanc, sombre ou en damier. Vous pouvez consulter et copier le code source, copier
l’image au format PNG ou enregistrer le SVG d’origine.

<details>
<summary>Voir une capture de la visionneuse SVG</summary>

![Visionneuse SVG avec choix du fond et accès au code source](docs/assets/rednight/viewer-en.png)

</details>

L’aperçu se limite aux SVG statiques pris en charge de 2 Mo maximum. Il ne change pas les formats d’image acceptés
par le modèle. La [PR nº 758](https://github.com/microsoft/FreeHand/pull/758) propose une version plus restreinte
au projet d’origine.

## Fiabilité et gestion des ressources

- **Intégrité des appels d’outils.** Lors d’une modification ou d’un retour en arrière dans une conversation OpenAI
  Responses, Freehand vérifie que chaque appel a un résultat et inversement. Il refuse les modifications qui séparent
  ces paires et sauvegarde les données endommagées au lieu de relancer les outils. Cela évite les erreurs HTTP 400
  à répétition dues aux résultats sans appel correspondant.
- **Index de l’historique.** L’index incrémental est réutilisé sur disque et libéré en mémoire après chaque
  requête. La sortie des outils se charge par blocs à l’ouverture, sans réduire le contexte du modèle.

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

**[Windows natif](docs/windows.md) (préversion 0.2.0) :** installez Git for Windows et uv. Pour REDNIGHT,
lancez `.\install.ps1` dans PowerShell à la racine de ce dépôt, puis `freehand doctor` pour vérifier Git Bash.
`uv tool install --python 3.12 freehand-ai` installe la version Microsoft, **pas** celle de REDNIGHT.

| Branche | Rôle |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | Branche par défaut · version intégrée |
| `main` | Suit Microsoft Freehand sans les ajouts de cette édition |
| `feature/*`, `fix/*`, `refactor/*` | Développement, corrections et remaniement du code |
| `pr/*` | Correctifs isolés à soumettre au projet d’origine |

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
