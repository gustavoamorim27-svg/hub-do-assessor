#!/usr/bin/env python3
"""Coletor da parte Ações da aba "FIIs e ações" do Hub (roda no GitHub Actions).

Grava acoes.json ao lado do Hub com as ações negociadas:
  - Fundamentus (resultado.php): cotação, P/L, P/VP, dividend yield, EV/EBITDA, margens,
    ROE, ROIC, liquidez, patrimônio líquido, dívida líquida/patrimônio, crescimento da receita;
  - Yahoo Finance (as com liquidez): nome, dividendos de 12 meses e variação da ação em 12 meses.
Dados públicos de mercado, sem criptografia. Mantém o arquivo anterior se tiver menos de 6 horas.
Uso: python acoes_coletar.py [acoes_anterior.json]
"""
import html, json, os, re, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fiis_coletar import baixar, num, yahoo, BRT, coletar_noticias, noticias_velhas  # noqa: E402

AQUI = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(AQUI, 'acoes.json')
LIQ_MIN = 300000   # R$/dia (média de 2 meses)

# Notícias dos Gráficos: o que mexe com cada ativo (o Hub casa o tema com o setor da empresa) e as ações
# americanas da lista. Ficam em acoes_noticias.json, junto com as dos tickers; tema começa com "#".
VERSAO = 2   # mude ao mexer nas buscas: força uma coleta nova
BUSCAS = {
    '#juros': '(Selic OR Copom OR "juros futuros" OR IPCA) when:6d',
    '#cambio': '("dólar hoje" OR "dólar fecha" OR "dólar sobe" OR "dólar cai") when:5d',
    '#fed': '(Fed OR Treasuries OR "juros dos EUA") when:6d',
    '#petroleo': '(petróleo Brent OR Opep) when:6d',
    '#minerio': '("minério de ferro" OR siderurgia aço) when:8d',
    '#celulose': 'celulose preço when:30d',
    '#consumo': '(varejo vendas OR "confiança do consumidor" OR desemprego IBGE) when:15d',
    '#bancos': '(inadimplência OR "mercado de crédito" OR bancos crédito) when:12d',
    '#construcao': '("crédito imobiliário" OR "Minha Casa Minha Vida" OR construtoras) when:15d',
    '#energia': '(Aneel OR "energia elétrica" tarifa OR saneamento) when:10d',
    '#fiis': '(IFIX OR "fundos imobiliários") when:7d',
    '#agro': '(soja preço OR "carne bovina" exportação OR frigoríficos) when:10d',
    '#tech': '(Nasdaq OR semicondutores OR "inteligência artificial" ações) when:6d',
    '#ouro': '(ouro onça preço) when:7d',
    '#cripto': '(bitcoin) when:4d',
    '#bolsa': '(Ibovespa) when:4d',
    '#eua': '("Wall Street" OR "S&P 500" OR "Dow Jones") when:4d',
    'AAPL': '"Apple" ações when:20d', 'MSFT': '"Microsoft" ações when:20d', 'NVDA': '"Nvidia" when:10d',
    'AMZN': '"Amazon" ações when:20d', 'GOOGL': '"Alphabet" OR "Google" ações when:20d', 'META': '"Meta" ações Zuckerberg when:30d',
    'TSLA': '"Tesla" ações when:20d', 'AVGO': '"Broadcom" when:30d', 'BRK-B': '"Berkshire Hathaway" when:30d',
    'JPM': '"JPMorgan" when:15d', 'LLY': '"Eli Lilly" when:30d', 'V': '"Visa" ações cartões when:45d',
    'NFLX': '"Netflix" ações when:30d', 'AMD': '"AMD" ações when:30d', 'PLTR': '"Palantir" when:30d',
}


def fundamentus():
    pag = baixar('https://www.fundamentus.com.br/resultado.php').decode('latin-1', 'replace')
    corpo = pag[pag.find('<tbody'):pag.find('</tbody>')]
    out = {}
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', corpo, re.S):
        t = [html.unescape(re.sub(r'<[^>]+>', '', td)).strip() for td in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(t) < 22 or not re.fullmatch(r'[A-Z]{4}\d{1,2}', t[0]):
            continue
        out[t[0]] = {
            't': t[0], 'preco': num(t[1]), 'pl': num(t[2]), 'pvp': num(t[3]), 'dy12': num(t[5]),
            'evebitda': num(t[11]), 'mbruta': num(t[12]), 'mliq': num(t[14]), 'roic': num(t[16]), 'roe': num(t[17]),
            'liq': num(t[18]), 'pl_patr': num(t[19]), 'divpl': num(t[20]), 'cresc5': num(t[21]),
        }
    if len(out) < 200:
        raise SystemExit('Fundamentus veio com poucas ações (%d): mantém o anterior' % len(out))
    return out


def main():
    ant = {}
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        try:
            ant = json.load(open(sys.argv[1], encoding='utf-8'))
        except Exception:  # noqa: BLE001
            ant = {}
    em = ant.get('em') or ''
    if em:
        try:
            if datetime.now(BRT) - datetime.fromisoformat(em) < timedelta(hours=6) and len(ant.get('acoes') or []) > 100:
                json.dump(ant, open(SAIDA, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
                print('acoes.json recente (%s): mantido' % em)
                if noticias_velhas(sys.argv[2] if len(sys.argv) > 2 else None, VERSAO):
                    coletar_noticias([x['t'] for x in ant['acoes'][:150]], os.path.join(AQUI, 'acoes_noticias.json'),
                                     sys.argv[2] if len(sys.argv) > 2 else None, BUSCAS, VERSAO)
                return
        except Exception:  # noqa: BLE001
            pass
    base = {t: a for t, a in fundamentus().items() if (a.get('liq') or 0) >= LIQ_MIN and (a.get('preco') or 0) > 0}
    antigos = {a['t']: a for a in (ant.get('acoes') or [])}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for t, d in ex.map(yahoo, list(base)):
            if d:
                base[t].update(d)
            elif t in antigos:
                for k in ('nome', 'var12', 'spark', 'ultDiv', 'ultDivEm', 'div12', 'divs'):
                    if k in antigos[t]:
                        base[t][k] = antigos[t][k]
    for t, a in base.items():
        if not a.get('nome') and t in antigos and antigos[t].get('nome'):
            a['nome'] = antigos[t]['nome']
        p = a.get('preco')
        if p and a.get('div12') and a.get('var12') is not None:
            a['ret12'] = round(a['var12'] + a['div12'] / (p / (1 + a['var12'] / 100)) * 100, 2)
    lista = sorted(base.values(), key=lambda a: -(a.get('liq') or 0))
    out = {'em': datetime.now(BRT).isoformat(timespec='seconds'), 'fonte': 'Fundamentus e Yahoo Finance', 'acoes': lista}
    json.dump(out, open(SAIDA, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('acoes.json: %d ações, %d com dados do Yahoo' % (len(lista), sum(1 for a in lista if a.get('nome'))))
    coletar_noticias([a['t'] for a in lista[:150]], os.path.join(AQUI, 'acoes_noticias.json'),
                     sys.argv[2] if len(sys.argv) > 2 else None, BUSCAS, VERSAO)


if __name__ == '__main__':
    main()
