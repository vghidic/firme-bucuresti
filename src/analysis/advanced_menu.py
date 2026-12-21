"""Meniul extins; rulare: python -m src.analysis.advanced_menu."""
from __future__ import annotations
import argparse

from .search_firm import search
from .dataset_report import report
from .financial_chart import chart
from .company_profile import print_profile
from .company_prediction import print_prediction
from .peer_comparison import print_comparison
from .anomaly_profile import list_anomalies, explain_anomaly


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cui", help="Genereaza profil si predictie direct pentru acest CUI")
    args = parser.parse_args()
    if args.cui:
        try:
            print_prediction(args.cui)
        except (ValueError, FileNotFoundError) as exc:
            parser.exit(1, f"Eroare: {exc}\n")
        return

    while True:
        print("\n===== FIRME BUCURESTI =====\n"
              "1. Cautare dupa CUI\n2. Raport calitate\n3. Grafic financiar\n"
              "4. Profil complet firma\n5. Profil si predictie financiara\n"
              "6. Analiza detaliata a anomaliilor\n7. Comparare cu firme din acelasi CAEN\n0. Iesire")
        try:
            option = input("Optiune: ").strip()
            if option == "0":
                return
            if option == "1":
                search(input("CUI: "))
            elif option == "2":
                report()
            elif option == "3":
                chart(input("CUI: "))
            elif option == "4":
                print_profile(input("CUI: "))
            elif option == "5":
                print_prediction(input("CUI: "))
            elif option == "6":
                list_anomalies()
                cui = input("CUI din raport sau Enter pentru revenire: ").strip()
                if cui:
                    explain_anomaly(cui)
            elif option == "7":
                print_comparison(input("CUI: "))
            else:
                print("Optiune invalida. Introdu doar numarul optiunii.")
        except (ValueError, FileNotFoundError) as exc:
            print("Eroare:", exc)
        except (EOFError, KeyboardInterrupt):
            print("\nProgram incheiat.")
            return


if __name__ == "__main__":
    main()
