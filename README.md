# vogsync

[Français](#français) · [English](#english)

## Français

`vogsync` permet de travailler dans un seul dépôt Git contenant plusieurs
projets 42, puis de déployer chaque projet dans son dépôt Vogsphere séparé.
Ce dépôt contenant tous les projets est appelé **main repo** ; ses répertoires
de projet sont appelés **projects** : répertoires ordinaires ou sous-modules Git
de groupe explicitement enregistrés à la racine (voir ci-dessous).
La commande `git subtree split` extrait l'historique du projet et place ses
fichiers à la racine du dépôt de destination.

### Prérequis

- Linux, macOS ou Windows, Python 3.9 ou plus récent, Git et `git subtree`.
  Les commits de pointeur de groupe nécessitent Git 2.36+ (`git hook run`).
- Un compte GitHub et l'accès aux URL Vogsphere fournies par votre école.
- Une connexion et les droits d'accès aux dépôts concernés. Vogsphere peut
  n'être accessible que depuis le campus.

Aucun paquet Python ni droit administrateur n'est nécessaire.

### Skill pour assistants IA

Ce dépôt fournit un [skill vogsync](SKILL.md) qui explique aux assistants IA les
commandes, la configuration et les précautions à prendre avant un déploiement
forcé. Indiquez ce fichier à votre assistant IA. Pour qu'OpenCode le découvre
automatiquement dans votre monorepo, copiez-le sous
`.opencode/skills/vogsync.md` dans ce monorepo.

### Installation via GitHub Releases (recommandé sans cloner)

Téléchargez l'exécutable directement depuis la page **Releases** du dépôt :

```sh
# Linux / macOS :
mkdir -p ~/.local/bin
curl -fL -o ~/.local/bin/vogsync https://github.com/Gaeritag/vogsync/releases/latest/download/vogsync
chmod +x ~/.local/bin/vogsync
# Ou via pipx / pip depuis le dépôt ou une archive source :
# pipx install git+https://github.com/Gaeritag/vogsync.git
```

Sous Windows, téléchargez `vogsync-windows.zip`, extrayez `vogsync.py` et
`vogsync.bat` dans `%LOCALAPPDATA%\vogsync\bin`, puis ajoutez ce dossier au
**PATH utilisateur**. Vérifiez l'empreinte avec `SHA256SUMS.txt`.

### Installation sous Linux et macOS (depuis les sources)

Depuis le répertoire contenant `install.py` et `vogsync.py` :

```sh
python3 install.py install
```

L'exécutable est copié dans `~/.local/bin`. L'installateur refuse d'écraser un
fichier existant. Si ce répertoire n'est pas dans votre `PATH`, ajoutez cette
ligne à la configuration de votre shell, puis rechargez-la :

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Vous pouvez aussi lancer `python3 /chemin/vers/vogsync.py` sans installation.
Le même `install.py` gère les trois plateformes ; sans argument, il installe.

### Installation sous Windows

Installez Python 3.9+ (avec le lanceur `py` ou `python` dans le `PATH`) et
[Git for Windows](https://gitforwindows.org/), accessible dans le `PATH`.
Vérifiez `git subtree -h`. Depuis PowerShell ou l'invite de commandes, dans
ce clone contenant `install.py` et `vogsync.py` :

```powershell
py -3 install.py install
```

Ajoutez `%LOCALAPPDATA%\vogsync\bin` au **PATH utilisateur** dans les paramètres
Windows, puis ouvrez un nouveau terminal. `vogsync.bat` permet alors d'utiliser
`vogsync` normalement. Aucun droit administrateur n'est nécessaire et les
fichiers existants ne sont pas écrasés. Pour lancer sans installation :
`py -3 chemin\vers\vogsync.py --help`.
Si le lanceur `py` n'est pas disponible, utilisez `python install.py install`.

Les exemples suivants utilisent la syntaxe d'un shell POSIX ; sous Windows,
utilisez PowerShell (ou adaptez les guillemets simples en guillemets doubles
dans cmd.exe). Les droits de `.vogsync.json` sont gérés par les ACL Windows,
pas par `chmod` ; vérifiez les URL avant de commiter le fichier dans un dépôt privé.

### Mise à jour

Depuis votre clone de ce dépôt :

```sh
git pull --ff-only
python3 install.py update
```

`install.py update` vérifie la syntaxe de tous les modules de `vogsync/` puis
remplace atomiquement `~/.local/bin/vogsync` par une archive zipapp exécutable.
Il nécessite une installation existante et refuse les liens symboliques. Il ne
lance pas de pull automatiquement et ne modifie pas la configuration de vos projets.

Sous Windows, après `git pull --ff-only`, lancez `py -3 install.py update`
(ou `python install.py update`) depuis ce clone.
Il vérifie la syntaxe Python puis remplace les fichiers installés dans
`%LOCALAPPDATA%\vogsync\bin`. Une installation existante est nécessaire ; les
liens et répertoires sont refusés. Chaque fichier est remplacé atomiquement,
mais la mise à jour des deux fichiers n'est pas une transaction.
Aucun pull n'est lancé automatiquement. Les anciennes installations restent
compatibles ; les scripts `.sh` et `.bat` d'installation sont remplacés par `install.py`.

### Publier une release (mainteneurs)

1. Mettez à jour la version dans `vogsync/output.py` (`VERSION`) et `pyproject.toml`.
2. Créez un tag annoté `vX.Y.Z` et poussez-le (`git push origin vX.Y.Z`).
3. Le workflow `.github/workflows/release.yml` exécute les tests sur Linux, macOS
   et Windows, construit les artefacts via `scripts/build_release.py`, vérifie
   leurs empreintes `SHA256SUMS.txt` et publie la GitHub Release.

### Configuration pas à pas

#### 1. Créer le dépôt GitHub

1. Créez un compte sur [GitHub](https://github.com/) si nécessaire.
2. Créez un dépôt **privé** nommé `42-cursus`, vide ou initialisé avec un README.
3. Configurez votre authentification GitHub, par exemple avec une
   [clé SSH](https://docs.github.com/fr/authentication/connecting-to-github-with-ssh).
4. Copiez l'URL SSH ou HTTPS de clonage du dépôt.

#### 2. Cloner le dépôt et organiser les projets

```sh
git clone git@github.com:VOTRE_PSEUDO/42-cursus.git
cd 42-cursus
git config user.name 'Votre nom'
git config user.email 'votre-email@example.com'
mkdir -p libft ft_printf
# Ajoutez ensuite les fichiers de chaque projet dans son répertoire.
```

Remplacez l'URL et l'identité par les vôtres. Utilisez **un seul dépôt Git**,
avec un répertoire par projet directement à sa racine ; ne créez pas de dépôt
Git imbriqué dans chaque projet (sauf sous-module de groupe enregistré) :

```text
42-cursus/                # Main repo relié à GitHub
├── .git/
├── .vogsync.json         # URL Vogsphere à suivre dans Git
├── libft/
│   ├── Makefile
│   └── srcs/
└── ft_printf/
    ├── Makefile
    └── srcs/
```

Git ne suit pas les répertoires vides : ajoutez des fichiers avant de les
committer. Lors du déploiement de `libft`, son `Makefile` et son répertoire
`srcs/` seront à la racine du dépôt Vogsphere, sans le dossier parent `libft/`.

#### 3. Créer le premier commit et le pousser sur GitHub

Après avoir ajouté vos fichiers :

```sh
git add .
git commit -m 'Add initial projects'
git branch -M main
git push -u origin main
```

`-u` configure le suivi de la branche distante utilisé par les options de push
et de pull de `vogsync`. Si votre dépôt a déjà une branche et un suivi configuré,
conservez-les plutôt que de renommer la branche.

#### 4. Associer chaque projet à son dépôt Vogsphere

Récupérez auprès de votre école l'URL Vogsphere propre à chaque projet :

```sh
vogsync remote set libft 'URL_VOGSPHERE_LIBFT'
vogsync remote set ft_printf 'URL_VOGSPHERE_FT_PRINTF'
vogsync remote list

# Vérifiez puis commitez les URL avec le monorepo privé.
git add .vogsync.json
git commit -m 'Track Vogsphere configuration'
git push
```

Les URL sont stockées dans `.vogsync.json` à la racine du monorepo. Le fichier
n'est pas ignoré par défaut : commitez-le pour partager la configuration entre
vos ordinateurs. Vérifiez les URL avant de les publier et gardez le dépôt privé.
Si une ancienne règle `.gitignore` ignore le fichier, retirez cette règle avant
de l'ajouter à Git.

#### 5. Travailler chez soi et déployer au campus

Chez vous, commitez et poussez vos changements vers le main repo GitHub :

```sh
cd libft
git add .
vogsync commit -m 'Implement list functions' --push
```

Sur un ordinateur du campus, clonez le main repo, installez `vogsync`, puis :

```sh
cd 42-cursus
git pull
vogsync deploy libft --dry-run
vogsync deploy libft
```

Le projet cible doit être propre pour `deploy` : commitez ou mettez
de côté ses changements avant de déployer (les modifications non commitées dans
d'autres projets ne bloquent pas le déploiement). Seul l'historique déjà commité du
projet est extrait. Le dry-run vérifie la connexion en lecture, pas les droits
de push ; il ne pousse aucune référence.

`deploy` pousse d'abord **tout le main repo** vers le suivi de la branche courante
(normalement GitHub), sans forcer, puis déploie le projet sur Vogsphere. Une branche
avec un suivi est donc obligatoire, même sans `--pull`. Si le premier push échoue,
Vogsphere n'est pas modifié. Si seul le déploiement échoue, le main repo est déjà
sauvegardé ; corrigez le problème puis relancez `deploy`. Les deux push ne sont pas
une transaction.

Au campus, après avoir modifié un projet, un seul `deploy` pousse donc vers les
deux destinations :

```sh
git add libft
vogsync commit libft -m 'Fix at school'
vogsync deploy libft
```

Cela concerne `vogsync deploy`, pas un `git push` exécuté directement ni un push
depuis un clone séparé du projet : ces opérations ne synchronisent pas le monorepo.

**Attention :** `deploy` effectue un push forcé sur la branche distante choisie
(`master` par défaut). Il peut écraser son historique. Vérifiez toujours l'URL
et la branche de destination avant de déployer.

### Que fait exactement `deploy` ?

Le nom signifie **déployer un projet**. Depuis le monorepo :

```sh
vogsync deploy libft
```

1. Vérifie que `libft` existe, que le projet `libft` est propre (sans opération
   Git en cours dans le dépôt) et que la branche courante possède un suivi distant.
2. Extrait l'historique déjà commité de `libft` avec `git subtree split`.
3. Pousse **tout le monorepo** vers son suivi distant, normalement GitHub,
   **sans forcer**.
4. Pousse l'historique extrait vers le dépôt Vogsphere configuré pour `libft`,
   **en forçant**. Les fichiers du projet apparaissent directement à la racine
   du dépôt Vogsphere, sans le dossier parent `libft/`.

La commande **ne crée pas de commit** et n'envoie pas les changements non commités.
`--branch` choisit uniquement la branche Vogsphere (`master` par défaut), pas
la branche GitHub. `--dry-run` extrait l'historique et vérifie l'accès en lecture
à Vogsphere, mais **ne pousse vers aucun des deux dépôts**.

La commande s'appelait auparavant `render` ; utilisez désormais `deploy`.

### Commandes utiles

```sh
vogsync                              # Lancer l'assistant interactif (TUI)
vogsync remote get libft             # Afficher l'URL Vogsphere
vogsync remote list                  # Lister les URL configurées
vogsync commit -m 'Fix a bug'        # Commit préfixé selon le dossier courant
vogsync commit libft -a -m 'Fix'     # Modifications suivies de libft uniquement
vogsync commit -m 'Fix' --push       # Puis pousser vers le suivi Git
vogsync deploy libft --branch main   # Déployer sur une autre branche distante
vogsync deploy libft --pull           # Mettre à jour le main repo avant le split
vogsync pull libft                    # Récupérer depuis le dépôt distant du projet
vogsync pull libft --dry-run          # Vérifier l'accès au dépôt distant sans tirer
vogsync pull libft --branch main      # Tirer depuis une autre branche distante
vogsync pull libft --force            # Remplacer libft par le contenu distant (nouveau commit)
vogsync status                       # État local, sans accès réseau
vogsync status libft                 # État local de libft uniquement
vogsync status --remote              # Comparer chaque projet à master distant
vogsync status libft --remote        # Comparer uniquement libft à master distant
vogsync add libft                    # Préparer tous les changements de libft
vogsync diff libft                   # Voir les changements non préparés de libft
vogsync diff libft --cached          # Voir les changements préparés de libft
vogsync log libft                    # Historique des commits touchant libft
vogsync restore libft                # Annuler les changements non préparés de libft
vogsync restore libft --staged       # Retirer libft de l'index sans perdre les fichiers
vogsync doctor                       # Diagnostiquer Git et l'architecture locale
vogsync doctor --remote              # Vérifier aussi l'accès aux dépôts distants
vogsync --help
```

Pour un projet ordinaire, sans `-a`, `commit` inclut **tout l'index**, y compris les changements préparés
hors du projet. Avec `-a` et un projet actif ou indiqué, le commit est limité à
ce projet et les autres changements indexés restent dans l'index ; les nouveaux
fichiers non suivis ne sont pas ajoutés automatiquement. À la racine sans nom de
projet, le commit n'a pas de préfixe et `-a` concerne tout le dépôt.

`commit --push` et `deploy` nécessitent une branche avec un suivi distant configuré.
`status` sans projet conserve sa vue globale ; avec un projet, il limite les fichiers
et la vérification distante à ce projet. `add`, `diff`, `log` et `restore` acceptent
un nom de projet ou utilisent le répertoire courant ; à la racine, le nom est
obligatoire. `add` prépare aussi les nouveaux fichiers et les suppressions.
`restore` sans `--staged` **perd les modifications non préparées** du projet.
`--pull` utilise `git pull --ff-only` et peut modifier la branche locale même
avec `--dry-run`. `status --remote` vérifie les dépôts séquentiellement, avec
un délai SSH de 2 secondes et une limite totale de 10 secondes par interrogation.
Il compare toujours à `master`, même si vous déployez sur une autre branche.

### Récupérer un projet depuis son dépôt distant (`pull`)

```sh
vogsync pull libft                  # Récupérer depuis la branche master du projet
vogsync pull libft --branch main    # Choisir une autre branche distante
vogsync pull libft --dry-run        # Vérifier la branche distante sans rien modifier
vogsync pull libft --force          # Projets ordinaires : remplacer par le contenu distant
```

Pour un projet ordinaire, `pull` récupère la branche configurée dans `.vogsync.json`
directement dans `libft/` et crée un nouveau commit sur la branche courante du
main repo, sans toucher aux autres modifications préparées ou non suivies du dépôt :

- Si le dossier n'existe pas encore dans `HEAD`, il est créé et peuplé avec le contenu
  distant.
- Si l'historique distant est en avance rapide, ou s'il diverge sans conflit, le dossier
  est mis à jour (avance rapide ou fusion à 3 voies).
- En cas de conflit ou d'historiques sans ancêtre commun, `pull` s'arrête sans modifier
  vos fichiers ; `--force` permet de remplacer `libft/` par les fichiers distants dans
  un nouveau commit tout en conservant vos commits précédents dans l'historique.

Pour un groupe (sous-module), `pull` met à jour le dépôt du groupe lui-même
(avance rapide ou fusion sans conflit) et refuse `--force`. Pensez ensuite à
pousser le groupe vers son dépôt collaboratif puis à exécuter `vogsync pin GROUPE`.

### Diagnostiquer la configuration

```sh
vogsync doctor
vogsync doctor --remote --branch master
```

`doctor` affiche des résultats `OK`, `WARN` et `ERROR`, puis un bilan. Il vérifie
Git et `git subtree`, l'intégrité des objets Git, le premier commit, l'identité,
la branche et son suivi, les changements locaux et les opérations Git en cours.
Il rejette les dépôts imbriqués accidentels et les sous-modules mal enregistrés, vérifie les répertoires et
les fichiers commités des projets, ainsi que la validité, les permissions et
le fichier `.vogsync.json`. Il signale aussi les destinations partagées
entre projets ou correspondant au main repo, dangereuses avec le push forcé.
Les répertoires commités sans URL produisent un avertissement ; cela peut être
normal pour de la documentation ou des outils.

L'identité Git affiche les valeurs effectives de `user.name` et `user.email`.
Tous les projets sont vérifiés, même sans URL de déploiement. Les nouveaux
répertoires non ignorés sont également détectés ; ils doivent être commités.
Pour exclure un répertoire qui n'est pas un projet, éditez `.vogsync.json` :

```json
{
  "exclude": ["other"],
  "libft": "URL_VOGSPHERE_LIBFT",
  "ft_printf": "URL_VOGSPHERE_FT_PRINTF"
}
```

`exclude` est une clé réservée contenant des noms exacts de répertoires à la
racine (pas de chemins ni de motifs). Les anciennes configurations restent
valides et `remote set` préserve cette liste. Un répertoire exclu ne peut pas
avoir d'URL de projet. L'exclusion retire les vérifications propres au projet,
mais pas les contrôles de sécurité du main repo (dépôts imbriqués, index,
conflits, intégrité). Elle ne modifie pas les règles Git ni les fichiers suivis.
L'avertissement « No project Vogsphere URLs configured » concerne les URL
Vogsphere des projets, pas le remote `origin` du main repo.

Le diagnostic ne modifie aucun fichier ni aucune référence et ne fait ni split,
ni fetch, ni push. Par défaut, il est hors ligne ; les comparaisons au suivi
utilisent les références locales, potentiellement anciennes. `--remote` vérifie
l'accès en lecture au remote du main repo et aux dépôts des projets (10 secondes
maximum par interrogation), pas les droits de push ni la synchronisation.
`--branch` choisit la branche des projets (`master` par défaut). Le code de sortie
est `1` si une erreur est détectée, `0` sinon, même avec des avertissements.

### Projets de groupe (sous-modules)

Un projet collaboratif peut être un **sous-module Git enregistré directement à
la racine**. `.gitmodules` contient son chemin et son URL de collaboration ;
`.vogsync.json` garde uniquement l'URL Vogsphere et les exclusions existantes.
Les dépôts imbriqués non enregistrés, chemins imbriqués, liens symboliques et
sous-modules à l'intérieur d'un groupe ne sont pas pris en charge.

```sh
# Ajouter un nouveau dépôt partagé GitHub comme projet de groupe :
vogsync group add 'git@github.com:org/push_swap.git' push_swap --branch main
vogsync remote set push_swap 'URL_VOGSPHERE_FOURNIE_PAR_VOUS'

# Nouveau clone sur un autre poste :
git clone --recurse-submodules git@github.com:Gaeritag/42-cursus.git
cd 42-cursus
# Initialiser un groupe sur un clone existant (et basculer sur sa branche) :
vogsync group init push_swap
# Synchroniser les commits des coéquipiers depuis GitHub et épingler le parent :
vogsync group sync push_swap        # ou : vogsync pull push_swap --upstream
vogsync add push_swap
vogsync commit push_swap -m 'fix: correct sorting'
```

`vogsync group add URL GROUPE [--branch BRANCHE]` enregistre le sous-module,
sélectionne une branche de suivi locale et crée le commit d'enregistrement dans le
parent sans toucher à vos autres modifications en cours. `vogsync group init GROUPE`
initialise le sous-module et sort automatiquement du mode `HEAD` détaché.
`vogsync group sync [GROUPE] [--no-pin] [--push]` (ou `vogsync pull GROUPE --upstream`)
avance en fast-forward depuis le dépôt collaboratif GitHub et met à jour le
pointeur parent (tandis que `vogsync pull GROUPE` sans `--upstream` tire depuis
Vogsphere). Ne mettez jamais l'URL collaborative dans `.vogsync.json`.

`add`, `diff`, `log`, `restore` et `commit` opèrent **dans le groupe** ; depuis
son checkout (même un sous-répertoire), le contexte parent est retrouvé malgré
le fichier `.git`. Sans `-a`, seul l'index du groupe est commité ; `-a` inclut
ses modifications/suppressions suivies, jamais ses fichiers non suivis.
Les précautions de `restore` restent les mêmes : sans `--staged`, il détruit
les changements non préparés ; aucune restauration/initialisation n'est implicite.

Par défaut, `commit` crée ensuite un commit parent **limité au pointeur**, nommé
`chore(push_swap): update group repository revision`. Les changements parent
préparés ou non préparés restent intacts. Un pointeur déjà préparé qui serait
remplacé bloque le commit : inspectez `git diff --cached -- push_swap`, puis
retirez-le explicitement de l'index si souhaité. Les deux dépôts sont contrôlés
avant le premier commit (branche, identité, conflits, opérations Git, pointeur ;
suivis aussi avec `--push`). Les hooks parent standard de commit sont exécutés
sur un index isolé ; s'ils ajoutent d'autres fichiers, le commit parent est refusé.

- `commit push_swap --no-pin -m 'fix: sorting'` crée uniquement le commit de groupe.
- `pin push_swap` enregistre son HEAD actuel, y compris après un commit Git direct.
  Il ne pousse rien et ne vérifie pas sa disponibilité distante. Il accepte un
  pointeur déjà préparé identique à HEAD ; déjà enregistré, il ne fait rien.
- Sans `--push`, tout reste local. **Pousser le parent seul peut publier un
  pointeur vers un commit inaccessible** : poussez d'abord le groupe.
- Avec `--push`, vogsync pousse normalement le groupe vers son suivi **avant**
  le parent vers son suivi, sans forcer. Avec `--no-pin --push`, seul le groupe
  est poussé, et le pointeur parent reste non enregistré.

Ce n'est **pas atomique**. Si le commit parent échoue après le commit de groupe,
celui-ci est conservé : corrigez le hook/l'identité/le conflit, inspectez
`vogsync status push_swap`, puis `vogsync pin push_swap`. Si le groupe est poussé
mais pas le parent, réconciliez explicitement le parent puis `git push` depuis
le parent ; aucun pull, reset, rebase ou rollback automatique n'est effectué.
`status` et `doctor` distinguent l'état interne du groupe, sa branche/son suivi,
HEAD, le pointeur de l'index parent et le pointeur du commit parent. Ils restent
hors ligne sans `--remote`, sans initialiser, fetcher ou changer de branche.

Le déploiement de groupe utilise **son historique directement**, sans subtree.
Il exige le groupe initialisé et propre, `.gitmodules` propre, des branches avec suivis, et
un pointeur parent commité (et indexé) identique au HEAD du groupe. Un HEAD de
groupe détaché est refusé pour commit/pin/push/deploy : sélectionnez une branche.
L'ordre réel est : vérification que Vogsphere ne contient pas de commits d'un
coéquipier absents de votre branche locale, push normal du groupe, push normal
du parent, puis **push forcé uniquement vers Vogsphere**. Si Vogsphere possède
déjà un commit non présent dans votre `HEAD` local (par exemple poussé par un
coéquipier), `deploy` s'arrête avant de pousser les dépôts collaboratifs ;
synchronisez d'abord ou passez explicitement `--force` pour écraser Vogsphere.
Un échec arrête la suite et indique les destinations déjà poussées ; il faut
les droits de push sur les trois dépôts.
Une URL Vogsphere correspondant au parent ou au groupe (y compris les formes
SSH/HTTPS et réécritures courantes) est refusée ; vérifiez aussi les alias serveur.
`deploy push_swap --dry-run` ne pousse, ne commite, n'initialise et ne modifie
aucun pointeur/branche. `--pull` est **refusé pour les groupes**, même en dry-run :
mettez les deux dépôts à jour explicitement, choisissez la branche et épinglez
le HEAD relu. Le comportement `--pull` des projets ordinaires est inchangé.

### GitHub, origin et Vogsphere

Le remote Git du main repo et les URL Vogsphere sont distincts. `vogsync`
interroge Git pour connaître le suivi de la branche courante ; il ne parcourt
pas directement `.git`. Si ce suivi utilise `origin`, une modification avec
`git remote set-url origin NOUVELLE_URL` sera prise en compte pour les prochains
push et pull. Si le suivi utilise un autre remote, modifier `origin` ne le
change pas.

Pour le déploiement Vogsphere, `deploy` utilise l'URL du projet dans `.vogsync.json` : modifiez-la
avec `vogsync remote set PROJET NOUVELLE_URL_VOGSPHERE`. Ne pointez pas cette
URL vers la branche de votre main repo GitHub : le déploiement est forcé.

### Comprendre les notions Git

- **Dépôt et commit :** le dépôt conserve les fichiers et leur historique ; un
  commit enregistre une version. [Les bases de Git](https://git-scm.com/book/fr/v2/Les-bases-de-Git-Enregistrer-des-modifications-dans-le-d%C3%A9p%C3%B4t).
- **Index / staging :** `git add` prépare des changements pour le prochain
  commit. [Enregistrer des modifications](https://git-scm.com/book/fr/v2/Les-bases-de-Git-Enregistrer-des-modifications-dans-le-d%C3%A9p%C3%B4t).
- **Branche et `main` :** une branche est un pointeur vers un commit ; `main`
  est un nom courant pour la branche principale, pas une obligation.
  [Les branches Git](https://git-scm.com/book/fr/v2/Les-branches-avec-Git-Les-branches-en-bref).
- **`HEAD` et detached HEAD :** `HEAD` indique normalement la branche courante ;
  en mode détaché, il pointe directement vers un commit. Les opérations qui
  nécessitent le suivi d'une branche ne fonctionnent alors pas.
  [Documentation de git switch](https://git-scm.com/docs/git-switch#_detached_head).
- **Remote, `origin` et upstream :** un remote nomme un dépôt distant ; `origin`
  est le nom habituel du dépôt cloné. L'upstream est la branche distante suivie
  par une branche locale. [Dépôts distants](https://git-scm.com/book/fr/v2/Les-bases-de-Git-Travailler-avec-des-d%C3%A9p%C3%B4ts-distants) ·
  [Branches de suivi](https://git-scm.com/book/fr/v2/Les-branches-avec-Git-Les-branches-distantes).
- **Push forcé :** `--force` peut remplacer l'historique distant.
  [Documentation de git push](https://git-scm.com/docs/git-push#Documentation/git-push.txt---force).

---

## English

`vogsync` manages project-specific Vogsphere deployments from a **main repo**:
one Git repository containing all your **projects** as top-level directories.
Projects are regular directories or explicitly registered top-level group
submodules; each has a separate deployment repo.
It uses `git subtree split` to extract a project's committed history and put its
files at the root of the destination repository. The main repo stays unchanged
by the deployment, apart from the Git objects created by the split.

## Requirements

- Linux, macOS or Windows, with Python 3.9 or newer and Git, including `git subtree`.
  Group pointer commits require Git 2.36+ (`git hook run`).
- A main repo with projects as top-level directories.
- Network access and the appropriate credentials for your Git remotes. Vogsphere
  may only be reachable from campus.

No Python packages or root privileges are required.

## Skill for AI assistants

This repository includes a [vogsync skill](SKILL.md) that teaches AI assistants
the commands, configuration, and safeguards for force-push deployments. Point
your AI assistant to this file. For automatic discovery by OpenCode in your own
main repo, copy it there as `.opencode/skills/vogsync.md`.

## Installation from GitHub Releases

Download a pre-built zipapp from the repository's **Releases** page without cloning:

```sh
# Linux / macOS:
mkdir -p ~/.local/bin
curl -fL -o ~/.local/bin/vogsync https://github.com/Gaeritag/vogsync/releases/latest/download/vogsync
chmod +x ~/.local/bin/vogsync
# Or install via pipx / pip:
# pipx install git+https://github.com/Gaeritag/vogsync.git
```

On Windows, download `vogsync-windows.zip`, extract `vogsync.py` and
`vogsync.bat` into `%LOCALAPPDATA%\vogsync\bin`, and add that folder to your
**user PATH**. Verify downloads against `SHA256SUMS.txt`.

## Installation on Linux and macOS (from source)

From the directory containing `install.py` and `vogsync.py`, run:

```sh
python3 install.py install
```

This copies the executable to `~/.local/bin/vogsync`.

The installer will not overwrite an existing file. If `~/.local/bin` is not in
your `PATH`, add the following to your shell configuration, then start a new
shell or reload that configuration:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

You can also run `python3 /path/to/vogsync.py` without installing.
The same `install.py` handles all three platforms; omitting the argument installs.

## Installation on Windows

Install Python 3.9+ (with the `py` launcher or `python` on `PATH`) and
[Git for Windows](https://gitforwindows.org/), available on `PATH`.
Verify `git subtree -h`. From PowerShell or Command Prompt, in this checkout
(keep `install.py` beside `vogsync.py`), run:

```powershell
py -3 install.py install
```

Add `%LOCALAPPDATA%\vogsync\bin` to your **user PATH** in Windows settings, then
open a new terminal. The installed `vogsync.bat` lets you run `vogsync` normally.
No administrator privileges are needed; existing files are not overwritten.
Alternatively, run `py -3 path\to\vogsync.py --help` without installing.
If the `py` launcher is unavailable, use `python install.py install`.

The examples below use POSIX shell syntax. On Windows, use PowerShell, or replace
single quotes with double quotes in cmd.exe; adapt shell-specific commands such
as `mkdir -p`. Configuration access is controlled by Windows ACLs, not `chmod`;
Review the URLs and commit `.vogsync.json` to your private main repo.

## Updating

From your clone of this repository:

```sh
git pull --ff-only
python3 install.py update
```

`install.py update` checks Python syntax across `vogsync/` and atomically
replaces `~/.local/bin/vogsync` with a self-contained zipapp archive. An existing
installation is required; symlinks and non-regular destinations are refused. It
does not pull automatically or change your projects' configuration. No
administrator privileges are needed.

On Windows, run `py -3 install.py update` (or `python install.py update`)
after `git pull --ff-only` in this checkout.
It checks Python syntax and replaces the installed files in
`%LOCALAPPDATA%\vogsync\bin`. An existing installation is required; links and
directories are refused. Each file is replaced atomically, but the two-file
update is not a transaction. It does not pull or change project configuration.
Existing installations remain compatible; `install.py` replaces the old `.sh`
and `.bat` installation scripts.

### Cutting a release (maintainers)

1. Bump the version in `vogsync/output.py` (`VERSION`) and `pyproject.toml`.
2. Create a matching tag (`git tag vX.Y.Z`) and push it (`git push origin vX.Y.Z`).
3. `.github/workflows/release.yml` runs the test suite on Linux, macOS, and
   Windows, builds deterministic artifacts with `scripts/build_release.py`, and
   publishes the GitHub Release with `SHA256SUMS.txt`.

## Set up your main repo from scratch

### 1. Create your GitHub account and repository

1. Create an account at [github.com](https://github.com/) if you do not have one.
2. Create a **private** repository named `42-cursus`. You can initialize it with
   a README, or start with an empty repository.
3. Set up GitHub authentication on your computer, for example by adding an SSH
   key to your GitHub account. See [GitHub's SSH documentation](https://docs.github.com/en/authentication/connecting-to-github-with-ssh).
4. Copy the repository's SSH or HTTPS clone URL from GitHub.

### 2. Clone it and create project directories

```sh
git clone git@github.com:YOUR_USERNAME/42-cursus.git
cd 42-cursus
git config user.name 'Your Name'
git config user.email 'your-email@example.com'

mkdir -p libft ft_printf
# Add your project files inside these directories.
```

Replace the clone URL and Git identity with your own. Git does not track empty
directories, so add actual project files before committing them.

The expected layout is one Git repository with a **top-level directory per
project**, not an accidental nested Git repository (registered group submodules
are the exception):

```text
42-cursus/                 # Main repo, connected to GitHub as origin
├── .git/                  # Git's local repository data
├── .vogsync.json          # Vogsphere URL mappings to track in Git
├── libft/
│   ├── Makefile
│   └── srcs/
└── ft_printf/
    ├── Makefile
    └── srcs/
```

When you deploy `libft`, its `Makefile` and `srcs/` appear at the root of the
separate libft Vogsphere repository. Only committed history affecting that
directory is included. Files outside `libft/` are not deployed.

### 3. Commit and connect the main repo branch

After adding project files, create an initial commit and push it to GitHub:

```sh
git add .
git commit -m 'Add initial projects'
git branch -M main
git push -u origin main
```

The `-u` flag configures the upstream used by `vogsync commit --push` and
`vogsync deploy` (including its optional `--pull`). If you already have an established branch and upstream,
use those instead of renaming your branch.

### 4. Configure a Vogsphere destination for each project

Obtain the dedicated Vogsphere URL for each project from your school. From the
main repo, associate each existing project directory with its own URL:

```sh
vogsync remote set libft 'YOUR_LIBFT_VOGSPHERE_URL'
vogsync remote set ft_printf 'YOUR_FT_PRINTF_VOGSPHERE_URL'
vogsync remote list

# Review the URLs, then commit the configuration to your private monorepo.
git add .vogsync.json
git commit -m 'Track Vogsphere configuration'
git push
```

`.vogsync.json` is not ignored by default. Commit it to share the mappings across
computers. Review the URLs before publishing and keep the monorepo private. If
an older `.gitignore` rule ignores the file, remove that rule before adding it.

### 5. Work at home and deploy from campus

At home, commit and push changes to your GitHub main repo:

```sh
cd libft
git add .
vogsync commit -m 'Implement list functions' --push
```

On a campus computer, clone the same GitHub main repo, install `vogsync`, and
use the project URL from the tracked configuration. After pulling your main repo
changes, check and deploy the project:

```sh
git pull
vogsync deploy libft --dry-run
vogsync deploy libft
```

### GitHub origin versus Vogsphere URLs

These are separate destinations:

- **Main repo remote (GitHub):** Git stores `origin` in its repository
  configuration. `vogsync commit --push` and `vogsync deploy` use the
  current branch's configured upstream, which is often `origin`. They ask Git
  for that configuration; they do not read `.git` files directly. If that
  upstream uses `origin`, changing its URL with `git remote set-url origin URL`
  is picked up by subsequent pushes and pulls. If the branch uses a different
  upstream remote, changing `origin` does not change that upstream.
- **Vogsphere project URLs:** `vogsync deploy` reads the project's URL from
  `.vogsync.json`, not from `origin`. Change it with
  `vogsync remote set PROJECT NEW_VOGSPHERE_URL`.

This separation is important: `deploy` force-pushes a project's extracted
history and must not be pointed at your GitHub main repo branch.

## Example workflow

Suppose your main repo contains `libft/` and `ft_printf/`:

```sh
cd ~/42-cursus

# Store the project's Vogsphere URL in the monorepo configuration.
vogsync remote set libft 'git@vogsphere.example:libft'
vogsync remote list

# Review and commit the configuration.
git add .vogsync.json
git commit -m 'Track Vogsphere configuration'

# Work on the project and create a prefixed main repo commit.
cd libft
git add .
vogsync commit -m 'Implement string functions'

# On campus, check connectivity before deploying.
vogsync deploy libft --dry-run
vogsync deploy libft
```

Replace the example URL with the repository URL supplied by your school.
`deploy` deploys committed history only and requires the target project to be clean.

## Commands

### Interactive mode

Run `vogsync` without arguments in a terminal to open the interactive assistant.
It inspects the repository offline, highlights the next recommended actions
(identity, remotes, uncommitted project changes, group pinning, pushing/pulling,
or deploying), and walks through confirmations before making changes.

### Manage remotes

```sh
vogsync remote set libft 'git@vogsphere.example:libft'
vogsync remote get libft
vogsync remote list
```

Mappings are stored as a JSON object in `.vogsync.json` at the repository root.
`remote set` does not change `.gitignore`; add the file to Git yourself. The file
is created with permissions `0600` on POSIX (Windows uses inherited ACLs);
existing file permissions are not changed.

### Commit changes

```sh
# Inside libft/, creates a commit named "[libft] Fix memory leak".
vogsync commit -m 'Fix memory leak'

# Include tracked modifications and deletions in libft/.
vogsync commit -a -m 'Clean up error handling'

# From the repository root, specify the project explicitly.
vogsync commit libft -a -m 'Fix edge cases'

# Push the commit to the current branch's configured upstream.
vogsync commit -m 'Finish tests' --push
```

For regular projects, the active project is the top-level directory containing the current working
directory. At the repository root, omitting the project creates an unprefixed
commit with a warning. `-a` includes tracked modifications and deletions, not
new untracked files. With an active or specified project, `-a` limits the commit
to that project; changes staged in other projects remain staged. Without `-a`,
the commit includes **all staged changes**, even those outside the project. At
the repository root with no project, `-a` applies to the whole repository.

`--push` requires a branch with a configured upstream; it is not available from
a detached HEAD. A failed push does not undo the commit.

### Deploy a project

```sh
vogsync deploy libft --dry-run       # Split and check remote connectivity
vogsync deploy libft                 # Push the monorepo, then deploy to Vogsphere master
vogsync deploy libft --branch main   # Deploy to a different remote branch
vogsync deploy libft --pull          # Fast-forward from the upstream first
```

`deploy` first pushes **the whole main repo** to the current branch's configured
upstream (normally GitHub), without force, then deploys the project split to
Vogsphere. A branch with an upstream is required even without `--pull`.
If the main repo push fails (for example, GitHub has newer commits), Vogsphere
is not updated: review the changes and pull/reconcile before retrying. If the
Vogsphere push fails, the main repo has already been pushed; fix the destination
or access problem and retry `deploy`. These two pushes are not a transaction.

After editing at school, commit your changes and deploy once to update both:

```sh
git add libft
vogsync commit libft -m 'Fix at school'
vogsync deploy libft
```

This behavior applies to `vogsync deploy`, not to a plain `git push` or a push
from a separate project clone; those do not synchronize the monorepo. No campus
detection or Git hooks are needed; the same command works wherever both remotes
are reachable.

The dry run validates the upstream configuration, performs the split and checks
Vogsphere read connectivity, but does not verify push permissions or push to
either destination. `--pull` uses `git pull --ff-only`; it can update the local
branch even when combined with `--dry-run`.

#### What exactly does `deploy` do?

From your monorepo, `vogsync deploy libft`:

1. Checks that the project exists, the target project has no uncommitted changes
   (and no Git operation is in progress), and the current branch has an upstream.
2. Extracts `libft`'s committed history using `git subtree split`.
3. Pushes **the whole monorepo** to its upstream, normally GitHub, **without force**.
4. **Force-pushes** the extracted history to the configured libft Vogsphere repo.
   Project files appear directly at its root, without the parent `libft/` directory.

It **does not create a commit** or deploy uncommitted changes. `--branch` selects
only the Vogsphere branch (`master` by default), not the GitHub branch.
`--dry-run` extracts history and checks Vogsphere read access, but pushes nothing
to either destination. The command was previously named `render`; use `deploy` now.

**Warning:** deployment force-pushes to the selected remote branch and can
overwrite its existing history. Check that the destination is correct before
running it. The split is pushed directly by commit ID; no temporary local branch
is created.

### Pull a project from its remote URL

```sh
vogsync pull libft                  # Pull from the project's remote master branch
vogsync pull libft --branch main    # Pull from a different remote branch
vogsync pull libft --dry-run        # Check remote branch reachability without modifying files
vogsync pull libft --force          # Regular projects: replace with remote contents in a new commit
```

For a regular project, `pull` fetches the branch from the project URL configured in
`.vogsync.json` directly into `libft/` and creates a new commit in the main repo,
leaving unrelated staged, unstaged, or untracked files untouched:

- If the project does not exist in `HEAD` yet, the directory is created and populated
  from the remote branch.
- Fast-forward updates and non-conflicting 3-way merges update `libft/` cleanly.
- On conflicts or unrelated histories, `pull` stops without changing local files;
  `--force` replaces `libft/` with the remote branch's files in a new commit while
  preserving your earlier commits in `git log`.

For a group submodule, `pull` fetches and merges into the group checkout itself
(fast-forward or clean merge only), rejects `--force`, and leaves pinning to the
parent explicit (`vogsync pin GROUP` after reviewing and pushing the group).

### Check status

```sh
vogsync status            # Local repository status and configured remotes
vogsync status libft      # Only libft's changes and configured remote
vogsync status --remote   # Also compare each project against remote master
vogsync status libft --remote  # Compare only libft against remote master
vogsync add libft         # Stage all libft changes, including new/deleted files
vogsync diff libft        # Show unstaged libft changes
vogsync diff libft --cached  # Show staged libft changes
vogsync log libft         # Show commits affecting libft
vogsync restore libft     # Discard unstaged libft changes
vogsync restore libft --staged  # Unstage libft changes
```

Without a project, `status` still shows the whole repository. The other project
Git commands use the current project's directory when no name is supplied, and
require a name at the repository root. They only affect the selected project;
`restore` without `--staged` **discards its unstaged changes**. These commands
operate on the main repo for regular projects, or inside registered group
repositories, never on the separate Vogsphere repository.

The default status does not contact the network. With `--remote`, each remote
check uses a two-second SSH connection timeout and a ten-second overall
process timeout. Checks are sequential, so multiple unreachable remotes may
still take time. Synchronization is compared against `master`, even if you
deploy to another branch with `deploy --branch`.

### Diagnose your setup

```sh
vogsync doctor                          # Read-only, offline diagnosis
vogsync doctor --remote                 # Also check remote read access
vogsync doctor --remote --branch main   # Check a different project branch
```

Run this from the main repo root or any directory inside it. Results are marked
`OK`, `WARN`, or `ERROR`, followed by a summary and actionable guidance. Checks cover:

- Git and `git subtree` availability, Git object integrity, and an initial commit.
- Git identity (including the configured name and email), branch/upstream configuration, cached ahead/behind counts,
  uncommitted changes, and Git operations in progress.
- Accidental nested repositories (including `.git` files), malformed submodule/gitlink registrations, and merge conflicts.
- Configuration validity and permissions for untracked configuration files.
- All discovered projects, whether or not they have Vogsphere URLs: existing,
  non-symlink, top-level directories with committed trees or registered group gitlinks. Committed directories,
  configured projects, and new non-hidden, non-ignored directories are checked.
- Shared project destinations and project URLs pointing back to the main repo,
  including common SSH/HTTPS spellings and Git URL rewrites. These checks catch
  common mistakes, but cannot identify every server alias: always verify destinations.
- Projects without Vogsphere URLs, with a configuration command for each.

**Main repo remotes** (such as GitHub `origin`) and **project Vogsphere URLs**
are independent. “No project Vogsphere URLs configured”
means no project destinations are stored in `.vogsync.json`; it does not mean
your main repo is missing `origin`. `doctor --remote` checks all configured
project destinations; without a URL, it can only check a project locally.

#### Exclude non-project directories

Edit the tracked `.vogsync.json`, keeping any existing project URLs:

```json
{
  "exclude": ["other"],
  "libft": "YOUR_LIBFT_VOGSPHERE_URL",
  "ft_printf": "YOUR_FT_PRINTF_VOGSPHERE_URL"
}
```

`exclude` is a reserved key containing exact top-level directory names, not paths
or glob patterns. Old URL-only configurations still work, and `remote set`
preserves the exclusions. An excluded directory cannot also have a project URL;
remove it from `exclude` before configuring one. Exclusions skip project-specific
diagnostics and missing-URL warnings, not main repo safety checks such as nested
repositories, index conflicts, object integrity, or working-tree status. They do
not change Git tracking or ignore rules. A configuration containing only
`{"exclude": ["other"]}` is valid too.

Doctor does not modify files or refs, split history, fetch, or push. By default
it never contacts remotes, and upstream comparisons use possibly stale local refs.
With `--remote`, it checks read access to each main repo remote and each configured
project destination, with the same ten-second timeout per query as `status --remote`.
Project branch checks use `master` unless `--branch` is given; a missing remote
branch is a warning because the first deployment can create it. Read access does
not prove push permissions or synchronization; use `status --remote` to compare
deployed history. A diagnosis cannot guarantee a later deployment will succeed.

Exit status is `1` when errors are found and `0` otherwise, including warnings.
Doctor reports problems but never fixes them automatically.

### Group projects (Git submodules)

A collaboration repository can be a **properly registered top-level submodule**.
`.gitmodules` is the source of truth for its path and collaboration clone URL.
`.vogsync.json` still stores only separate Vogsphere destinations and exclusions;
old configurations remain valid. Unregistered nested repositories, nested paths,
symlinks and submodules inside groups remain unsupported.

```sh
# Register a shared GitHub collaboration repository as a group submodule:
vogsync group add 'git@github.com:org/push_swap.git' push_swap --branch main
vogsync remote set push_swap 'YOUR_SEPARATE_VOGSPHERE_URL'

# Fresh clone on another computer:
git clone --recurse-submodules git@github.com:Gaeritag/42-cursus.git
cd 42-cursus
# Existing non-recursive clone: initialize and attach a tracking branch:
vogsync group init push_swap
# Pull teammates' commits from the shared GitHub repo and pin the parent pointer:
vogsync group sync push_swap        # or: vogsync pull push_swap --upstream
vogsync add push_swap
vogsync commit push_swap -m 'fix: correct sorting'
```

`vogsync group add URL GROUP [--branch BRANCH]` runs `git submodule add`, checks
out a local tracking branch, and commits only `.gitmodules` and the gitlink in
the parent. `vogsync group init GROUP` initializes the submodule and selects its
tracking branch instead of leaving HEAD detached. `vogsync group sync [GROUP]
[--no-pin] [--push]` (or `vogsync pull GROUP --upstream`) fast-forwards from the
collaboration upstream and pins the parent pointer (whereas `vogsync pull GROUP`
without `--upstream` pulls from Vogsphere). Never store collaboration URLs in
`.vogsync.json`.

`add`, `diff`, `log`, `restore` and `commit` route to the group repository.
Invoking inside its checkout (including subdirectories) resolves back to the
parent monorepo even though `.git` is a file. Group `commit` without `-a` includes
all of the **group's** staged changes, not the parent index. With `-a`, tracked
modifications/deletions in the group are included, never untracked files.
`restore` still discards unstaged changes unless `--staged` is used; no changes
are ever discarded implicitly.

By default, committing a group automatically creates **two separate commits**:

1. The group commit, using your message unchanged.
2. A parent commit containing **only the gitlink update**, with message
   `chore(push_swap): update group repository revision`.

Unrelated parent staged/unstaged work and index entries are preserved. An
already-staged pointer that would be overwritten blocks the operation before
the group commit: inspect `git diff --cached -- push_swap` and explicitly unstage
it if appropriate. Branch state, identity, conflicts, in-progress operations and
pointer safety are checked before either commit; `--push` also preflights both
upstreams. Parent pre-commit, prepare-commit-msg, commit-msg and post-commit hooks
run with an isolated index. Hooks that add unrelated entries to it are rejected
before recording the parent commit. The branch update uses compare-and-swap;
there is no broad parent add/commit or reset. Signing follows `commit.gpgSign`.

```sh
vogsync commit push_swap --no-pin -m 'fix: sorting'  # Group only
vogsync pin push_swap                             # Record current group HEAD
vogsync commit push_swap -a -m 'fix: sorting' --push
```

`pin` also handles commits made directly with Git. An already-staged pointer
equal to current group HEAD is accepted; if already recorded it is a safe no-op.
It never pushes or checks remote availability, so it can record an **unpublished**
commit. Without `--push`, commits stay local and vogsync warns: publishing the
parent alone could reference an unavailable group commit. **Push the group first.**
With `--push`, the group is pushed normally to its configured upstream first,
then the parent normally to its upstream. Neither push is forced. With
`--no-pin --push`, only the group is pushed and the parent pointer is unrecorded.

**Recovery:** these operations are not atomic. If the group commit succeeds but
the parent commit fails, it is retained; the error reports group HEAD and parent
pointers. Fix the reported hook/identity/conflict, inspect `vogsync status
push_swap`, then run `vogsync pin push_swap`. If the group push fails, the parent
is not pushed. If only the parent push fails, the group is already published:
review/reconcile the parent explicitly and run `git push` there. No successful
commit is reset/deleted and no automatic pull, rebase, merge or rollback occurs.

`status` and `doctor` explain initialization, branch/upstream (cached counts),
internal staged/unstaged changes, group HEAD, parent index pointer and committed
parent pointer, plus missing deployment URLs. Offline checks never clone,
initialize, fetch or select a branch. A detached group HEAD is blocked for
commit/pin/push/deploy: select a branch explicitly first.

Group `deploy` requires the group initialized and clean, `.gitmodules` clean, branches with
upstreams, and committed/index parent pointers matching group HEAD. It deploys
the group's **committed history directly**, not a subtree split:

1. Verify that the target Vogsphere branch has no commits missing from the local group branch (unless `--force` is passed).
2. Normal push to the group's collaboration upstream.
3. Normal push to the main repo upstream.
4. **Force-push only** the selected group commit to the explicitly configured
   Vogsphere destination/branch (`master` by default).

If Vogsphere already has commits not reachable from your local group HEAD (for
example, pushed by a teammate), `deploy` (and `--dry-run`) stops before pushing
either collaboration repository; pull/sync first or pass `--force` explicitly.
You need push permissions on all three destinations. Each failure stops the
remaining pushes and reports the destinations already published; fix the cause
and retry, without automatic rollback. Destinations matching either collaboration
repository are rejected, including common SSH/HTTPS spellings and Git URL
rewrites; unknown server aliases still require human verification.
`deploy push_swap --dry-run` checks configuration/read access but never pushes,
commits, initializes, changes branches or updates pointers. Group **`--pull` is
explicitly rejected**, even with `--dry-run`: update both repositories yourself,
select the group branch, review HEAD and pin it before deploying. Regular-project
`--pull` behavior remains unchanged.

### Help and version

```sh
vogsync --help
vogsync deploy --help
vogsync --version
```

Commands return `0` on success, `1` for operational errors and `2` for invalid
command-line arguments.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Tests use temporary local Git repositories; no network or Python dependencies
are needed. Git and `git subtree` must be installed.

## Git concepts and further reading

- **Repository and commit:** A repository holds your files and history; a
  commit records a version. [Recording changes](https://git-scm.com/book/en/v2/Git-Basics-Recording-Changes-to-the-Repository).
- **Index / staging area:** `git add` prepares changes for a commit.
  [Recording changes](https://git-scm.com/book/en/v2/Git-Basics-Recording-Changes-to-the-Repository).
- **Branch and `main`:** A branch points to a commit; `main` is a common name
  for the primary branch, not a requirement.
  [Branches in a nutshell](https://git-scm.com/book/en/v2/Git-Branching-Branches-in-a-Nutshell).
- **`HEAD` and detached HEAD:** `HEAD` normally identifies the current branch;
  when detached, it points directly to a commit instead. Operations requiring a
  branch upstream will not work in that state.
  [Detached HEAD documentation](https://git-scm.com/docs/git-switch#_detached_head).
- **Remote, `origin`, and upstream:** A remote names another repository;
  `origin` is the usual name for the repository you cloned. An upstream is the
  remote branch tracked by a local branch.
  [Working with remotes](https://git-scm.com/book/en/v2/Git-Basics-Working-with-Remotes) ·
  [Tracking branches](https://git-scm.com/book/en/v2/Git-Branching-Remote-Branches).
- **Force push:** `--force` can replace remote history.
  [git push documentation](https://git-scm.com/docs/git-push#Documentation/git-push.txt---force).
