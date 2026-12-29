# CoMaps Test

Version modifiée de [CoMaps](https://codeberg.org/comaps/comaps) (licence Apache 2.0) : coût du trajet, stations et commerces sur le trajet, parkings, mini-fenêtre de navigation, historique des trajets, routes à éviter, suivi d'une trace GPX, « Mes trajets », sauvegarde complète. Projet personnel, sans lien avec l'équipe de CoMaps.

- `trip-cost.patch` : les modifications.
- `.github/workflows/trip-cost-apk.yml` : fabrique l'APK. Onglet **Actions** → **Trip cost APK** → **Run workflow**, puis télécharger `trip-cost-apk`.
- `.github/workflows/trip-cost-test.yml` et `test/ecran.py` : utilisent l'application dans un téléphone Android virtuel et gardent les captures d'écran.
