from html.parser import HTMLParser
import urllib.error
import time
import os, re, json, datetime as dt, email.utils, urllib.request, urllib.parse, xml.etree.ElementTree as ET, unicodedata, sys
from concurrent.futures import ThreadPoolExecutor
FEEDS=[('NVIDIA Newsroom','https://nvidianews.nvidia.com/releases.xml','press_release','en'),('AMD IR','https://ir.amd.com/news-events/press-releases/rss','press_release','en'),('Samsung Newsroom','https://news.samsung.com/global/feed/rss','press_release','en'),('TrendForce','https://www.trendforce.com/feed/Semiconductors.html','research','en'),('TrendForce','https://www.trendforce.com/feed/Energy.html','research','en'),('TrendForce','https://www.trendforce.com/feed/Communication.html','research','en')]
# Search feeds supplement direct publisher feeds; no paid-content bypass.
QUERIES=[
('Memory','(HBM OR DRAM OR NAND OR enterprise SSD) semiconductor'),
('Foundry','(TSMC OR Samsung Foundry OR Intel Foundry OR CoWoS)'),
('Equipment','(ASML OR Applied Materials OR Lam Research OR semiconductor equipment)'),
('AI chips','(NVIDIA OR AMD OR Broadcom OR AI ASIC)'),
('Cloud','(Microsoft OR Amazon AWS OR Google Cloud OR Meta OR Oracle) AI datacenter capex'),
('Networking','(CPO OR silicon photonics OR optical transceiver OR Ethernet) AI'),
('Power','data center (power OR cooling OR financing)'),
('Servers','(Wiwynn OR Quanta OR Wistron OR Foxconn) AI server'),
('Memory IR','(Micron OR SK hynix OR Kioxia OR Sandisk) earnings OR memory'),
('Korea','반도체 (삼성전자 OR SK하이닉스 OR HBM OR 수출)'),
('Korea equipment','반도체 (장비 OR 소부장 OR 파운드리 OR 패키징)'),
('Statistics','(SEMI OR WSTS OR SIA OR TrendForce) semiconductor sales shipments'),
]
for label,q in QUERIES:
    ko=label.startswith('Korea')
    params={'q':q+' when:7d','hl':'ko' if ko else 'en-US','gl':'KR' if ko else 'US','ceid':'KR:ko' if ko else 'US:en'}
    FEEDS.append(('Google News '+label,'https://news.google.com/rss/search?'+urllib.parse.urlencode(params),'news','ko' if ko else 'en'))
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
    # Do not invent midnight or a time zone for an incomplete publication date.
    if d.tzinfo is None:return None
    return d.astimezone(dt.timezone.utc).isoformat()
def feed_label(feed):
    if feed[0]=='TrendForce':
        return 'TrendForce / '+feed[1].rsplit('/',1)[-1].split('.')[0]
    return feed[0]

def publication_date(entry):
    # Prefer original publication metadata, regardless of XML element order.
    for field in ('pubDate','published','date'):
        value=date(get(entry,field))
        if value:return value
    return None

def parse(raw,feed):
    source,_,kind,lang=feed
    root=ET.fromstring(raw); rows=[]
    if local(root.tag) not in ('rss','feed','RDF'):
        raise ValueError('unexpected feed format')
    dates=[]; invalid=0
    for e in root.iter():
        if local(e.tag) not in ('item','entry'):continue
        published=publication_date(e)
        dates.append(published)
        title=' '.join(get(e,'title').split()); url=get(e,'link')
        if not url:
            url=next((l.attrib.get('href','') for l in e if local(l.tag)=='link' and l.attrib.get('rel','alternate')=='alternate'),'')
        u=urllib.parse.urlsplit(url)
        if not title or not key(title) or len(title)>2000 or u.scheme not in ('http','https') or not u.hostname:
            invalid+=1
            continue
        summary=re.sub(r'<[^>]+>',' ',get(e,'description','summary','content'))
        corpus=title+' '+summary
        tags=[k for k,v in SECTORS.items() if re.search(v,corpus,re.I)]
        tickers=[k for k,v in TICKERS.items() if re.search(v,corpus,re.I)]
        if not tags:
            if kind=='press_release' or source.startswith('Google News'): tags=['미분류']
            else: continue
        rows.append(dict(title=title,url=url,source=source,published_at=published,sectors=tags,tickers=tickers,language=lang,article_type=kind,title_key=key(title)))
    return rows,dates,invalid

def diagnose(feed,result,now):
    rows,dates,invalid=result
    cutoff=now.astimezone(dt.timezone.utc).isoformat()
    pending=[d for d in dates if d and d>cutoff]
    latest=max((d for d in dates if d and d<=cutoff),default=None)
    selected=max((row['published_at'] for row in rows if row['published_at'] and row['published_at']<=cutoff),default=None)
    missing=dates.count(None)
    recent=(now-dt.timedelta(days=7)).isoformat()
    # A quiet press room is different from a broken feed. Search is explicitly when:7d.
    problem=None
    if not dates:problem='empty_feed'
    elif invalid:problem='invalid_title_or_link'
    elif missing:problem='missing_or_invalid_publication_date'
    elif pending:problem='future_publication_date'
    elif feed[0].startswith('Google News ') and latest<recent:problem='search_outside_7d'
    if problem:state=problem
    elif not rows:state='no_matching_articles'
    elif selected<recent:state='no_recent_matching_articles'
    else:state='ok'
    diag=dict(source=feed_label(feed),received=len(dates),count=len(rows),latest=selected,
              latest_in_feed=latest,missing_dates=missing,invalid_items=invalid,state=state)
    if pending:
        diag.update(future_dates=len(pending),next_publication=min(pending))
    return diag,problem

COMM_RSS='https://www.trendforce.com/feed/Communication.html'
COMM_INDEX='https://www.trendforce.com/presscenter/news/Telecommunications'

class TelecomIndex(HTMLParser):
    """Read headlines and their printed days only, never article bodies."""
    def __init__(self):
        super().__init__()
        self.items={}
        self.link=None
        self.parts=[]
        self.days=set()

    def handle_starttag(self,tag,attrs):
        if tag!='a':return
        url=urllib.parse.urljoin(COMM_INDEX,dict(attrs).get('href') or '')
        if re.fullmatch(r'https://www\.trendforce\.com/presscenter/news/\d{8}-\d+\.html',url):
            self.link=url
            self.parts=[]

    def handle_data(self,data):
        if self.link:self.parts.append(data)
        for value in re.findall(r'\b\d{1,2}\s+[A-Za-z]+\s+20\d\d\b',data):
            try:self.days.add(dt.datetime.strptime(value,'%d %B %Y').date())
            except ValueError:pass

    def handle_endtag(self,tag):
        if tag=='a' and self.link:
            title=' '.join(''.join(self.parts).split())
            if title and len(title)>len(self.items.get(self.link,'')):
                self.items[self.link]=title
            self.link=None

def telecom_index(raw,feed,now):
    page=TelecomIndex()
    page.feed(raw.decode('utf-8'))
    page.close()
    days=[]; rows=[]
    today=now.astimezone(dt.timezone(dt.timedelta(hours=8))).date()
    for url,title in page.items.items():
        day=dt.datetime.strptime(url.rsplit('/',1)[-1][:8],'%Y%m%d').date()
        if day not in page.days or day>today or not key(title) or len(title)>2000:
            raise ValueError('unverified headline or date')
        days.append(day)
        if (today-day).days>7:continue
        tags=[k for k,v in SECTORS.items() if re.search(v,title,re.I)]
        tickers=[k for k,v in TICKERS.items() if re.search(v,title,re.I)]
        # The index prints only a day. Preserve the dated canonical URL, never invent a time.
        rows.append(dict(title=title,url=url,source=feed[0],published_at=None,
                         sectors=tags or ['미분류'],tickers=tickers,language=feed[3],
                         article_type=feed[2],title_key=key(title)))
    if not days:raise ValueError('no verified telecom entries')
    return rows,dict(source=feed_label(feed),state='official_index_fallback',rss='empty_feed',
                     received=len(days),count=len(rows),latest_day=max(days).isoformat(),
                     precision='day',url=COMM_INDEX)

def collect(feeds):
    errors=[]; rows=[]; ok=0; diagnostics=[]
    # Pace distinct Google queries. Never retry a blocked request in this run.
    blocked=False
    def search(f):
        nonlocal blocked
        if blocked:return None
        time.sleep(1)
        try:return fetch(f)
        except urllib.error.HTTPError as exc:
            if exc.code in (403,429):blocked=True
            raise
    with ThreadPoolExecutor(max_workers=3) as pool, ThreadPoolExecutor(max_workers=1) as google:
        jobs=[google.submit(search,f) if f[0].startswith('Google News ') else pool.submit(fetch,f) for f in feeds]
        for f,j in zip(feeds,jobs):
            try:
                result=j.result()
                if result is None:
                    diagnostics.append(dict(source=feed_label(f),state='skipped_host_backoff'))
                    errors.append(dict(source=feed_label(f),error='skipped_host_backoff'))
                    continue
                now=dt.datetime.now(dt.timezone.utc)
                diag,problem=diagnose(f,result,now)
                if problem=='empty_feed' and f[1]==COMM_RSS:
                    fallback,diag=telecom_index(download(COMM_INDEX),f,now)
                    rows.extend(fallback)
                    diagnostics.append(diag)
                    ok+=1
                    continue
                # A future timestamp must not be consumed by an earlier checkpoint.
                ready=[r for r in result[0] if not r['published_at'] or r['published_at']<=now.isoformat()]
                diag['count']=len(ready)
                rows.extend(ready)
                diagnostics.append(diag)
                if problem:
                    errors.append({'source':feed_label(f),'feed':f[1],'error':problem})
                else:ok+=1
            except Exception as exc:
                problem=('HTTP_'+str(exc.code) if isinstance(exc,urllib.error.HTTPError)
                         else type(exc).__name__)
                errors.append({'source':feed_label(f),'feed':f[1],'error':problem})
                diagnostics.append({'source':feed_label(f),'state':problem})
    return rows,ok,errors,diagnostics

def download(url):
    req=urllib.request.Request(url,headers={'User-Agent':'NeukimNewsReader/1.1 (RSS reader)','Cache-Control':'no-cache'})
    with urllib.request.urlopen(req,timeout=20) as r: raw=r.read(4_000_001)
    if len(raw)>4_000_000:raise ValueError('oversize feed')
    return raw

def fetch(feed):
    return parse(download(feed[1]),feed)

def main():
    rows,ok,errors,diagnostics=collect(FEEDS)
    unique=[]; titles=set();urls=set()
    for r in rows:
        if r['title_key'] not in titles and r['url'] not in urls:
            titles.add(r['title_key']);urls.add(r['url']);unique.append(r)
    print(json.dumps({'feed_diagnostics':diagnostics},ensure_ascii=False),flush=True)
    audience='feeling-news-ingest-1491010760'
    token_url=os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']
    token_url+=('&' if '?' in token_url else '?')+urllib.parse.urlencode({'audience':audience})
    req=urllib.request.Request(token_url,headers={'Authorization':'Bearer '+os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})
    with urllib.request.urlopen(req,timeout=20) as r: token=json.load(r)['value']
    for i in range(0,max(1,len(unique)),100):
        payload={'items':unique[i:i+100],'sources_ok':ok,'errors':errors}
        req=urllib.request.Request('https://ieervhaxmaioqybqrcri.supabase.co/functions/v1/feeling-news-ingest',data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
        sent=dt.datetime.now(dt.timezone.utc).isoformat()
        start=time.monotonic()
        with urllib.request.urlopen(req,timeout=30) as r: print(r.read().decode())
        print(json.dumps(dict(batch=i//100+1,sent_at=sent,ack_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                              elapsed_ms=round((time.monotonic()-start)*1000))),flush=True)
    print(json.dumps({'seen':len(rows),'unique':len(unique),'sources_ok':ok,'errors':errors},ensure_ascii=False))
    return 0 if ok else 1
if __name__=='__main__':sys.exit(main())
