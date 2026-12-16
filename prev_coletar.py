"""Fundos de previdência (CVM) e indicadores mensais para o Hub.

Gera a pasta prev/ (publicada no GitHub Pages junto com o Hub):
  prev/lista.json       cadastro dos fundos de previdência em funcionamento (CVM, registro de classes)
  prev/s/NN.json        cota de fim de mês de cada fundo, em 64 lotes (NN = CNPJ % 64)
  prev/indicadores.json CDI, IPCA, poupança, dólar, Ibovespa, IFIX e S&P 500 mês a mês
  prev/estado.json      controle da coleta (meses já processados)

Fontes públicas: Portal de Dados Abertos da CVM (informe diário e registro de fundos), SGS do
Banco Central, estatísticas de índices da B3 e Yahoo Finance / Stooq (S&P 500).

Na primeira vez lê o histórico desde 2016; depois só refaz os dois últimos meses.
Uso: python prev_coletar.py [pasta_anterior]
"""
import csv, io, json, os, re, sys, time, zipfile, base64, urllib.request, urllib.parse
from datetime import date, datetime, timezone

AQUI = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(AQUI, 'prev')
ANTERIOR = sys.argv[1] if len(sys.argv) > 1 else SAIDA
UA = 'Mozilla/5.0 (compatible; HubDoAssessor/1.0; +https://gustavoamorim27-svg.github.io/hub-do-assessor/)'
CVM = 'https://dados.cvm.gov.br/dados/FI/'
INICIO = 2016
LOTES = 64


def baixar(url, tentativas=4, timeout=180):
    erro = None
    for k in range(tentativas):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            erro = e
            time.sleep(3 + 5 * k)
    raise RuntimeError('falhou ' + url + ': ' + str(erro))


def get_json(url):
    return json.loads(baixar(url, timeout=60).decode('utf-8'))


def so_digitos(t):
    return re.sub(r'\D', '', t or '')


def ler_json(caminho, padrao):
    try:
        with open(caminho, encoding='utf-8') as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return padrao


def gravar(caminho, dados):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, 'w', encoding='utf-8') as f:
        json.dump(dados, f, ensure_ascii=False, separators=(',', ':'))


# ------------------------------------------------------------------ cadastro
def cadastro():
    z = zipfile.ZipFile(io.BytesIO(baixar(CVM + 'CAD/DADOS/registro_fundo_classe.zip')))
    txt = z.read('registro_classe.csv').decode('latin-1')
    linhas = csv.reader(io.StringIO(txt), delimiter=';')
    cab = next(linhas)
    ix = {k: i for i, k in enumerate(cab)}
    fundos = {}
    for f in linhas:
        if len(f) < len(cab) - 2:
            continue
        anb = f[ix['Classificacao_Anbima']] or ''
        if not anb.startswith('Previd'):
            continue
        if not f[ix['Situacao']].startswith('Em Funcionamento'):
            continue
        c = so_digitos(f[ix['CNPJ_Classe']])
        if len(c) != 14:
            continue
        nome = ' '.join((f[ix['Denominacao_Social']] or '').split())
        try:
            pl = round(float(f[ix['Patrimonio_Liquido']] or 0))
        except ValueError:
            pl = 0
        fundos[c] = {
            'c': c,
            'n': nome,
            'a': anb.replace('Previdência ', ''),
            'pl': pl,
            'xp': 1 if re.search(r'\bXP\b', nome) else 0,
            'ms': 1 if re.search(r'\bMASTER\b', nome) else 0,
            'ini': f[ix['Data_Inicio']] or '',
        }
    return fundos


# ------------------------------------------------------------------ informe diário
def meses_desde(a, m):
    hoje = date.today()
    while (a, m) <= (hoje.year, hoje.month):
        yield a, m
        m += 1
        if m == 13:
            a, m = a + 1, 1


_FMT = {}


def alvo_formatado(alvo):
    """CNPJs no formato do informe diário (00.000.000/0000-00)."""
    k = id(alvo)
    if k not in _FMT:
        _FMT[k] = {'%s.%s.%s/%s-%s' % (c[:2], c[2:5], c[5:8], c[8:12], c[12:]) for c in alvo}
    return _FMT[k]


def processa_csv(txt, alvo, dados):
    """dados[cnpj][AAAA-MM] = [dia, cota, pl, cotistas, sub]; fica a última data do mês."""
    linhas = txt.splitlines()
    if not linhas:
        return 0
    cab = linhas[0].split(';')
    ix = {k: i for i, k in enumerate(cab)}
    iC = ix.get('CNPJ_FUNDO_CLASSE', ix.get('CNPJ_FUNDO'))
    iS = ix.get('ID_SUBCLASSE')
    iD, iQ, iP, iN = ix['DT_COMPTC'], ix['VL_QUOTA'], ix['VL_PATRIM_LIQ'], ix.get('NR_COTST')
    n = 0
    fmt = alvo_formatado(alvo)
    for l in linhas[1:]:
        f = l.split(';')
        if len(f) <= iQ:
            continue
        c = f[iC]
        if c not in fmt and c not in alvo:
            continue
        c = so_digitos(c)
        sub = 1 if (iS is not None and f[iS]) else 0
        d = f[iD]
        mes = d[:7]
        try:
            q = float(f[iQ])
        except ValueError:
            continue
        if q <= 0:
            continue
        reg = dados.setdefault(c, {})
        atual = reg.get(mes)
        # classe sem subclasse vale mais que subclasse; entre iguais, a data mais recente
        if atual is None or (sub, ) < (atual[4], ) or (sub == atual[4] and d > atual[0]):
            try:
                pl = round(float(f[iP] or 0))
            except ValueError:
                pl = 0
            cot = int(f[iN]) if iN is not None and f[iN].isdigit() else 0
            reg[mes] = [d, q, pl, cot, sub]
            n += 1
    return n


def processa_zip(url, alvo, dados):
    z = zipfile.ZipFile(io.BytesIO(baixar(url)))
    for nome in z.namelist():
        if nome.lower().endswith('.csv'):
            processa_csv(z.read(nome).decode('latin-1'), alvo, dados)


def informes(alvo, estado, dados):
    feitos = set(estado.get('meses', []))
    hoje = date.today()
    ult = {(hoje.year, hoje.month)}
    pm = (hoje.year, hoje.month - 1) if hoje.month > 1 else (hoje.year - 1, 12)
    ult.add(pm)
    anos_hist = [a for a in range(INICIO, 2021) if ('%d' % a) not in feitos]
    for a in anos_hist:
        print('histórico', a, flush=True)
        processa_zip(CVM + 'DOC/INF_DIARIO/DADOS/HIST/inf_diario_fi_%d.zip' % a, alvo, dados)
        feitos.add('%d' % a)
    for a, m in meses_desde(2021, 1):
        k = '%04d-%02d' % (a, m)
        if k in feitos and (a, m) not in ult:
            continue
        print('mês', k, flush=True)
        try:
            processa_zip(CVM + 'DOC/INF_DIARIO/DADOS/inf_diario_fi_%04d%02d.zip' % (a, m), alvo, dados)
            if (a, m) not in ult:
                feitos.add(k)
        except Exception as e:  # noqa: BLE001
            print('  sem arquivo', k, e, flush=True)
    estado['meses'] = sorted(feitos)


# ------------------------------------------------------------------ indicadores
def sgs(codigo, inicio='01/01/2000'):
    """[[AAAA-MM-DD, valor], ...] do SGS; pede em janelas de 10 anos (limite da API)."""
    out = []
    a0 = int(inicio[-4:])
    hoje = date.today()
    while a0 <= hoje.year:
        a1 = min(a0 + 9, hoje.year)
        url = ('https://api.bcb.gov.br/dados/serie/bcdata.sgs.%d/dados?formato=json&dataInicial=01/01/%d&dataFinal=31/12/%d'
               % (codigo, a0, a1))
        try:
            for p in get_json(url):
                d, m, a = p['data'].split('/')
                out.append(['%s-%s-%s' % (a, m, d), float(p['valor'])])
        except Exception as e:  # noqa: BLE001
            print('  sgs', codigo, a0, e, flush=True)
        a0 = a1 + 1
    return out


def b3_indice(indice, ano0):
    """Fechamento de fim de mês de um índice da B3 (estatísticas diárias por ano)."""
    out = {}
    for a in range(ano0, date.today().year + 1):
        q = base64.b64encode(json.dumps({'index': indice, 'language': 'pt-br', 'year': str(a)}).encode()).decode()
        try:
            j = get_json('https://sistemaswebb3-listados.b3.com.br/indexStatisticsProxy/IndexCall/GetPortfolioDay/' + q)
        except Exception as e:  # noqa: BLE001
            print('  b3', indice, a, e, flush=True)
            continue
        for m in range(1, 13):
            ultimo = None
            for r in j.get('results') or []:
                v = r.get('rateValue%d' % m)
                if v:
                    ultimo = float(v.replace('.', '').replace(',', '.'))
            if ultimo:
                out['%04d-%02d' % (a, m)] = ultimo
        time.sleep(0.4)
    return out


def sp500():
    out = {}
    try:
        url = ('https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?period1=946684800&period2='
               + str(int(time.time())) + '&interval=1mo')
        j = get_json(url)['chart']['result'][0]
        for ts, v in zip(j['timestamp'], j['indicators']['quote'][0]['close']):
            if v:
                d = datetime.fromtimestamp(ts, timezone.utc)
                out['%04d-%02d' % (d.year, d.month)] = round(v, 2)
    except Exception as e:  # noqa: BLE001
        print('  yahoo sp500', e, flush=True)
    if len(out) < 100:
        try:
            txt = baixar('https://stooq.com/q/d/l/?s=%5Espx&i=m').decode()
            for l in txt.splitlines()[1:]:
                f = l.split(',')
                if len(f) >= 5 and f[0][:4].isdigit() and int(f[0][:4]) >= 2000:
                    out[f[0][:7]] = float(f[4])
        except Exception as e:  # noqa: BLE001
            print('  stooq sp500', e, flush=True)
    return out


def indicadores():
    meses = []
    for a, m in meses_desde(2000, 1):
        meses.append('%04d-%02d' % (a, m))
    idx = {k: i for i, k in enumerate(meses)}

    def vazio():
        return [None] * len(meses)

    ser = {}
    # taxas do mês (% no mês)
    for nome, cod in (('cdi', 4391), ('ipca', 433)):
        v = vazio()
        for d, x in sgs(cod):
            if d[:7] in idx:
                v[idx[d[:7]]] = x
        ser[nome] = v
    pou = vazio()
    for cod in (25, 195):  # séries de aniversário (rentabilidade do dia 1 ao dia 1 do mês seguinte)
        for d, x in sgs(cod):
            if d.endswith('-01') and d[:7] in idx and pou[idx[d[:7]]] is None:
                pou[idx[d[:7]]] = x
    for d, x in sgs(7828, '01/01/2012'):  # regra nova (mensal, a partir de mai/2012)
        if d[:7] in idx:
            pou[idx[d[:7]]] = x
    ser['poup'] = pou
    # níveis de fim de mês
    dol = vazio()
    for d, x in sgs(3695):
        if d[:7] in idx:
            dol[idx[d[:7]]] = x
    ser['dolar'] = dol
    for nome, ind, a0 in (('ibov', 'IBOV', 2000), ('ifix', 'IFIX', 2011)):
        v = vazio()
        for k, x in b3_indice(ind, a0).items():
            if k in idx:
                v[idx[k]] = x
        ser[nome] = v
    v = vazio()
    for k, x in sp500().items():
        if k in idx:
            v[idx[k]] = x
    ser['sp500'] = v
    # corta os meses finais sem nenhum dado
    while meses and all(ser[s][-1] is None for s in ser):
        meses.pop()
        for s in ser:
            ser[s].pop()
    return {
        'geradoEm': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'meses': meses,
        'tipo': {'cdi': 'taxa', 'ipca': 'taxa', 'poup': 'taxa', 'dolar': 'nivel', 'ibov': 'nivel', 'ifix': 'nivel', 'sp500': 'nivel'},
        'series': ser,
        'fontes': 'SGS/BCB (CDI 4391, IPCA 433, poupança 25/195/7828, dólar 3695), B3 (Ibovespa, IFIX), Yahoo/Stooq (S&P 500)',
    }


# ------------------------------------------------------------------ main
def main():
    t0 = time.time()
    estado = ler_json(os.path.join(ANTERIOR, 'estado.json'), {})
    try:
        ind = indicadores()
        gravar(os.path.join(SAIDA, 'indicadores.json'), ind)
        print('indicadores ok', len(ind['meses']), 'meses', flush=True)
    except Exception as e:  # noqa: BLE001
        print('indicadores falhou', e, flush=True)
        ant = ler_json(os.path.join(ANTERIOR, 'indicadores.json'), None)
        if ant:
            gravar(os.path.join(SAIDA, 'indicadores.json'), ant)

    fundos = cadastro()
    print('fundos de previdência em funcionamento:', len(fundos), flush=True)
    # dados anteriores (lotes) para não reprocessar o histórico
    dados = {}
    for k in range(LOTES):
        lote = ler_json(os.path.join(ANTERIOR, 's', '%02d.json' % k), {})
        for c, r in lote.items():
            m0 = r.get('m0')
            if not m0:
                continue
            a, m = int(m0[:4]), int(m0[5:7])
            reg = {}
            for q in r.get('q', []):
                if q:
                    # dado já salvo: data vazia e prioridade baixa, qualquer linha nova do mesmo mês vale mais
                    reg['%04d-%02d' % (a, m)] = ['', q, 0, 0, 9]
                m += 1
                if m == 13:
                    a, m = a + 1, 1
            dados[c] = reg
    if not dados:
        estado = {}
    informes(set(fundos), estado, dados)

    # lotes e lista
    lotes = [{} for _ in range(LOTES)]
    lista = []
    for c, f in fundos.items():
        reg = dados.get(c) or {}
        ks = sorted(reg)
        if not ks:
            continue
        a, m = int(ks[0][:4]), int(ks[0][5:7])
        q = []
        while True:
            k = '%04d-%02d' % (a, m)
            v = reg.get(k)
            q.append(round(v[1], 8) if v else None)
            if k >= ks[-1]:
                break
            m += 1
            if m == 13:
                a, m = a + 1, 1
        u = reg[ks[-1]]
        lotes[int(c) % LOTES][c] = {'m0': ks[0], 'q': q, 'd': u[0]}
        f2 = dict(f)
        f2['m0'] = ks[0]
        f2['d'] = u[0]
        if u[2]:
            f2['pl'] = u[2]
        if u[3]:
            f2['cot'] = u[3]
        # rentabilidade em 12 meses (cota de fim de mês)
        if len(q) >= 13 and q[-1] and q[-13]:
            f2['r12'] = round((q[-1] / q[-13] - 1) * 100, 2)
        lista.append(f2)
    for k, lote in enumerate(lotes):
        gravar(os.path.join(SAIDA, 's', '%02d.json' % k), lote)
    lista.sort(key=lambda x: -x.get('pl', 0))
    gravar(os.path.join(SAIDA, 'lista.json'), {
        'geradoEm': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'lotes': LOTES,
        'fundos': lista,
        'fonte': 'CVM · Dados Abertos (registro de classes e informe diário)',
    })
    estado['atualizadoEm'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    gravar(os.path.join(SAIDA, 'estado.json'), estado)
    print('ok', len(lista), 'fundos com cota ·', round(time.time() - t0), 's', flush=True)


if __name__ == '__main__':
    main()
