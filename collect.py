import os, re, json, datetime as dt, email.utils, urllib.request, urllib.parse, xml.etree.ElementTree as ET, unicodedata, sys
from concurrent.futures import ThreadPoolExecutor
FEEDS=[('NVIDIA Newsroom','https://nvidianews.nvidia.com/releases.xml','press_release','en'),('AMD IR','https://ir.amd.com/news-events/press-releases/rss','press_release','en'),('Samsung Newsroom','https://news.samsung.com/global/feed/rss','press_release','en'),('TrendForce','https://www.trendforce.com/feed/Semiconductors.html','research','en'),('TrendForce','https://www.trendforce.com/feed/Energy.html','research','en'),('TrendForce','https://www.trendforce.com/feed/Communication.html','research','en')]
SECTORS={'HBM·DRAM':r'\bhbm\d*\w*\b|\bdram\b|\bddr[456]\b|고대역폭|디램','NAND·SSD':r'\bnand\b|\bssd\b|kv cache|낸드','GPU·ASIC':r'\bgpu\b|\baccelerator\b|\bai chip|\bfpg[a]\b|\basic\b|\bepyc\b|가속기','광통신·네트워크':r'optical|ethernet|transceiver|\bcpo\b|\bnetwork\w*\b|광통신','전력·냉각':r'\bpower\b|cooling|thermal|\bhvac\b|전력|냉각','서버':r'\bserver\w*\b|\brack\b|서버','반도체 장비':r'etch|lithograph|deposition|metrology|본딩|패키징|packaging|bonding','AI 인프라':r'data cent[er]+|ai infrastructure|인프라|데이터센터|\bsemiconductor\w*\b|\bartificial intelligence\b|\bai\b'}
TICKERS={'005930':r'\bsamsung\b|삼성전자','000660':r'\bsk hynix\b|하이닉스','MU':r'\bmicron\b|마이크론','NVDA':r'\bnvidia\b|엔비디아','AMD':r'\bamd\b','AVGO':r'\bbroadcom\b','HPE':r'\bhpe\b','SNDK':r'\bsandisk\b','TSM':r'\btsmc\b','MSFT':r'\bmicrosoft\b','AMZN':r'\bamazon\b|\baws\b','GOOGL':r'\bgoogle\b','META':r'\bmeta\b','VRT':r'\bvertiv\b','MRVL':r'\bmarvell\b'}
def key(t):
    return re.sub(r'[^\w]+',' ',unicodedata.normalize('NFKC',t).lower().replace('_',' '),flags=re.UNICODE).strip()
def local(tag): return tag.rsplit('}',1)[-1]
def get(el,*names):
    for e in el:
        if local(e.tag) in names and e.text and e.text.strip(): return e.text.strip()
    return ''
def date(s):
    if not s:return None
    try: d=email.utils.parsedate_to_datetime(s)
    except (ValueError,TypeError,OverflowError):
        try:d=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
        except ValueError:return None
    if d.tzinfo is None:d=d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).isoformat()
def parse(raw,feed):
    source,_,kind,lang=feed
    root=ET.fromstring(raw); rows=[]
    for e in root.iter():
        if local(e.tag) not in ('item','entry'):continue
        title=' '.join(get(e,'title').split()); url=get(e,'link')
        if not url:
            url=next((l.attrib.get('href','') for l in e if local(l.tag)=='link' and l.attrib.get('rel','alternate')=='alternate'),'')
        u=urllib.parse.urlsplit(url)
        if not title or not key(title) or len(title)>2000 or u.scheme not in ('http','https') or not u.hostname:continue
        tags=[k for k,v in SECTORS.items() if re.search(v,title,re.I)]
        tickers=[k for k,v in TICKERS.items() if re.search(v,title,re.I)]
        if not tags:continue
        rows.append(dict(title=title,url=url,source=source,published_at=date(get(e,'pubDate','published','updated','date')),sectors=tags,tickers=tickers,language=lang,article_type=kind,title_key=key(title)))
    return rows
def fetch(feed):
    req=urllib.request.Request(feed[1],headers={'User-Agent':'NeukimNewsReader/1.0 (RSS reader)'})
    with urllib.request.urlopen(req,timeout=20) as r: raw=r.read(4_000_001)
    if len(raw)>4_000_000:raise ValueError('oversize feed')
    return parse(raw,feed)
def main():
    errors=[]; rows=[]; ok=0
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(fetch,f) for f in FEEDS]
        for f,j in zip(FEEDS,jobs):
            try:rows+=j.result();ok+=1
            except Exception as e:errors.append({'source':f[0],'feed':f[1],'error':type(e).__name__})
    unique=[]; titles=set();urls=set()
    for r in rows:
        if r['title_key'] not in titles and r['url'] not in urls:
            titles.add(r['title_key']);urls.add(r['url']);unique.append(r)
    audience='feeling-news-ingest-1491010760'
    token_url=os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']
    token_url+=('&' if '?' in token_url else '?')+urllib.parse.urlencode({'audience':audience})
    req=urllib.request.Request(token_url,headers={'Authorization':'Bearer '+os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})
    with urllib.request.urlopen(req,timeout=20) as r: token=json.load(r)['value']
    for i in range(0,max(1,len(unique)),100):
        payload={'items':unique[i:i+100],'sources_ok':ok,'errors':errors}
        req=urllib.request.Request('https://ieervhaxmaioqybqrcri.supabase.co/functions/v1/feeling-news-ingest',data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
        with urllib.request.urlopen(req,timeout=30) as r: print(r.read().decode())
    print(json.dumps({'seen':len(rows),'unique':len(unique),'sources_ok':ok,'errors':errors},ensure_ascii=False))
    return 0 if ok else 1
if __name__=='__main__':sys.exit(main())
