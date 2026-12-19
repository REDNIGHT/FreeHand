[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · **Français** · [Español](README.es.md)

[Lancer cette version](#lancer-cette-version) · [Code source](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand · Édition REDNIGHT

Regroupez vos conversations avec l’IA dans une arborescence, retrouvez une question posée des centaines d’échanges
plus tôt et travaillez en parallèle dans des répertoires distincts. Cette version de Microsoft Freehand est maintenue
par la communauté. Ce n’est pas une distribution officielle de Microsoft.

> **La branche par défaut est `local-dev`.** Clonez ce dépôt pour obtenir l’édition REDNIGHT.

![Arborescence, chronologie et schéma SVG en cas de défaut de cache](docs/assets/rednight/conversations-en.png)

## Les nouveautés en bref

| Fonction | Ce que vous pouvez faire |
| --- | --- |
| [01 Arborescence et références](#01-arborescence-et-références) | Classer les tâches et citer une conversation |
| [02 Historique et chronologie](#02-historique-et-chronologie) | Retrouver une question et revenir au dernier échange |
| [03 Répertoires de travail](#03-répertoires-de-travail) | Changer de copie de travail sans perdre le fil |
| [04 Git et Mercurial](#04-git-et-mercurial) | Examiner les changements, les commits, les branches et les signets Hg |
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

## 02 Historique et chronologie

**La chronologie couvre toute la conversation. Le volet des messages ne charge que les passages nécessaires.**

Survolez un point pour lire la question, puis cliquez pour retrouver l’échange. Dans une longue conversation,
dépliez un groupe pour choisir un échange. Faites défiler dans un sens ou dans l’autre pour charger les messages
voisins. Même pendant la génération d’une réponse, vous pouvez relire les premiers échanges et revenir en un clic
à la réponse en cours.

![Aperçu du 18e échange sur 34, accès à la réponse et retour au dernier schéma](docs/assets/rednight/timeline-en.gif)

Les échanges récents s’affichent en premier. Un index mis à jour au fil de l’eau repère le début des questions dans
le journal. La sortie d’une commande se charge par blocs quand vous la dépliez. Ces optimisations ne suppriment pas
d’historique et ne raccourcissent pas le contexte transmis au modèle.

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

## 04 Git et Mercurial

**Les deux panneaux proposent cinq onglets : modifications, historique, branches, dépôts distants et répertoires de
travail.** Installez `git` ou `hg` selon le dépôt utilisé.

| Git · branches et fusions | Mercurial · signets et branches nommées |
| --- | --- |
| ![Branches Git](docs/assets/rednight/git-en.png) | ![Signets et branches Hg](docs/assets/rednight/hg-en.png) |

Les commandes s’adaptent au dépôt. Examinez les différences et l’historique, changez de branche ou gérez les signets
et les branches nommées de Mercurial. Freehand repère aussi les copies Hg Share existantes. Changer de branche sur
place et déplacer la conversation vers une autre copie de travail sont deux opérations distinctes.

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
- **Limites de ressources.** Freehand peut réutiliser en mémoire les index des deux dernières conversations consultées.
  Il ne conserve pas les index trop volumineux et ne précharge pas toute la sortie des outils repliés.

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

L’[application de bureau](desktop/README.md) cible macOS et Linux x64. Pour la lancer depuis les sources, il faut
aussi Node 22.12 ou une version ultérieure et la commande `freehand` dans le `PATH`. Une version native pour Windows
est prévue.

| Branche | Rôle |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | Branche par défaut · version intégrée |
| `main` | Code de base du projet amont et documentation du fork |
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
