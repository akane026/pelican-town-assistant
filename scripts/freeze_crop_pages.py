"""Freeze English crop and seed articles, their revisions and original stage PNGs."""
import argparse
import io
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from bs4 import BeautifulSoup
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stardew_agent.core import append, digest, now, read, write
from stardew_agent.parsing import cells, image_label, linked_name, norm_url, own_rows, tx

WIKI = 'https://stardewvalleywiki.com/'


def acquire(url, out):
    if urlsplit(url).scheme != 'https' or urlsplit(url).netloc != 'stardewvalleywiki.com':
        raise ValueError('Expected an English Wiki URL')
    time.sleep(1.1)
    response = subprocess.run(['curl', '--proto', '=https', '--silent', '--show-error', '--max-time', '30',
                               '--write-out', '\n%{http_code}', url], capture_output=True, check=True)
    body, status = response.stdout.rsplit(b'\n', 1)
    append(out/'acquisition.jsonl', {'at':now(), 'url':url, 'status':int(status), 'sha256':digest(body), 'bytes':len(body)})
    if status != b'200':
        raise ValueError(f'{url} returned HTTP {status.decode()}')
    return body


def store(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def freeze(out, pages, *, ingredient_icons=False, references=()):
    for folder in ('raw', 'assets'):
        (out/folder).mkdir(parents=True, exist_ok=True)
    source_path, asset_path = out/'sources.json', out/'assets.json'
    sources = {r['page_id']:r for r in read(source_path)} if source_path.exists() else {}
    assets = {r['url']:r for r in read(asset_path)} if asset_path.exists() else {}
    if not set(references).issubset(pages) or not set(sources).issubset(pages) or len(set(pages)) != len(pages):
        raise ValueError('Use a separate output directory for a different batch')
    urls = set()
    for page in pages:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_'-]*", page):
            raise ValueError('Invalid crop article title')
        path = out/'raw'/(page+'.html')
        source_url = WIKI+quote(page)
        previous = sources.get(page,{})
        url = previous.get('permalink',source_url)
        raw = path.read_bytes() if path.is_file() else acquire(url,out)
        if previous and digest(raw)!=previous['sha256']:
            raise ValueError('Frozen article hash changed: '+page)
        soup = BeautifulSoup(raw, 'lxml')
        heading = soup.select_one('#firstHeading')
        body = soup.select_one('.mw-parser-output')
        if heading is None or tx(heading).replace(' ','_')!=page or body is None:
            raise ValueError('Wrong article: '+page)
        versions = {q['oldid'][0] for link in soup.select('a[href*="oldid="]')
                    if (q:=parse_qs(urlsplit(link['href']).query)).get('title')==[page]}
        declared = set(re.findall(rb'"wgRevisionId"\s*:\s*(\d+)',raw))
        if len(versions)!=1 or {v.encode() for v in versions}!=declared:
            raise ValueError('Revision and permalink disagree: '+page)
        revision = next(iter(versions))
        zh = soup.select_one('.interlanguage-link a[hreflang="zh"][href]')
        sources[page] = {'page_id':page,'revision_id':revision,'sha256':digest(raw),
                         'path':str(path.relative_to(out)),'retrieved_url':previous.get('retrieved_url',url),
                         'permalink':WIKI+'mediawiki/index.php?'+urlencode({'title':page,'oldid':revision}),
                         'zh':unquote(urlsplit(zh['href']).path.strip('/')) if zh else None}
        pictures = [im for im in body.select('#infoboxtable img[src]')
                    if unquote(Path(urlsplit(norm_url(im['src'])).path).stem)==page]
        if not pictures and page not in references:
            raise ValueError('Missing item icon: '+page)
        if ingredient_icons:
            for row in body.select('#infoboxtable tr'):
                fields=cells(row)
                if len(fields)!=2 or tx(fields[0]).rstrip(':')!='Ingredients':continue
                linked={linked_name(a) for a in fields[1].find_all('a')} - {None}
                pictures.extend(im for im in fields[1].select('img[src]') if image_label(im,page) in linked)
        for table in body.select('table'):
            rows = own_rows(table)
            if rows and cells(rows[0]) and tx(cells(rows[0])[0])=='Stage 1':
                pictures.extend(table.select('img[src]'))
        urls.update(norm_url(im['src']) for im in pictures)
        if not path.is_file():
            store(path,raw)
        write(source_path,list(sources.values()))
    for url in sorted(urls):
        path = out/'assets'/unquote(Path(urlsplit(url).path).name)
        raw = path.read_bytes() if path.is_file() else acquire(url,out)
        if url in assets and digest(raw)!=assets[url]['sha256']:
            raise ValueError('Frozen sprite hash changed: '+url)
        with Image.open(io.BytesIO(raw)) as image:
            if image.format!='PNG':
                raise ValueError('Expected Wiki PNG: '+url)
            image.load()
        if not path.is_file():
            store(path,raw)
        assets[url] = {'url':url,'sha256':digest(raw),'path':str(path.relative_to(out))}
        write(asset_path,list(assets.values()))
    print(f'{len(sources)} articles, {len(assets)} original PNGs')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('pages',nargs='+')
    parser.add_argument('--ingredient-icons',action='store_true',help='Also freeze icons linked in the infobox ingredient cell.')
    parser.add_argument('--reference',action='append',default=[],help='Allow this article without its own infobox icon.')
    args=parser.parse_args()
    freeze(args.out.resolve(),args.pages,ingredient_icons=args.ingredient_icons,references=args.reference)
