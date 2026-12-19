from .search_firm import search
from .dataset_report import report
from .financial_chart import chart


def main():
    while True:
        print('\n1. Cautare dupa CUI\n2. Raport calitate\n3. Grafic financiar\n0. Iesire')
        option = input('Optiune: ').strip()
        try:
            if option == '0':
                break
            if option == '1':
                search(input('CUI: '))
            elif option == '2':
                report()
            elif option == '3':
                chart(input('CUI: '))
            else:
                print('Optiune invalida.')
        except (ValueError, FileNotFoundError) as exc:
            print(exc)


if __name__ == '__main__':
    main()
