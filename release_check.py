#!/usr/bin/env python3
"""Explicit, read-only update discovery. No download, install or scheduler."""
import argparse
import http.client
import json
import re
import ssl
import signal
import sys

from adaptive_sqm import VERSION

HOST='api.github.com'
REPO='Boubik/AdaptiveSQM'
MAX_RESPONSE=512*1024
ASSETS={'AdaptiveSQM.tar.gz','AdaptiveSQM.zip','SHA256SUMS'}
VERSION_RE=re.compile(r'([0-9]{1,6})\.([0-9]{1,6})(?:\.([0-9]{1,6}))?(?:-rc([1-9][0-9]{0,5}))?')


def version_key(value):
    if not isinstance(value,str):
        raise ValueError('Invalid version')
    m=VERSION_RE.fullmatch(value)
    if not m:
        raise ValueError('Unsupported version')
    major,minor,patch,rc=m.groups()
    return int(major),int(minor),int(patch or 0),rc is None,int(rc or 0)


def compare(installed,candidate):
    y=version_key(candidate)
    x=version_key(installed) if installed!='none' else None
    return 'new' if x is None or x<y else 'same' if x==y else 'older'


def decode(data):
    if len(data)>MAX_RESPONSE:
        raise ValueError('Oversized release response')
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate release response field')
            result[key]=value
        return result
    return json.loads(data,object_pairs_hook=unique)


def fetch_releases(channel):
    """Fixed HTTPS host/path, verified TLS, no redirects or credentials."""
    if channel not in ('stable','candidate'):
        raise ValueError('Invalid update channel')
    path='/repos/'+REPO+'/releases'+('/latest' if channel=='stable' else '?per_page=20')
    conn=http.client.HTTPSConnection(HOST,timeout=5,context=ssl.create_default_context())
    try:
        conn.request('GET',path,headers={'Accept':'application/vnd.github+json',
                     'User-Agent':'AdaptiveSQM-update-check','Accept-Encoding':'identity',
                     'X-GitHub-Api-Version':'2022-11-28'})
        with conn.getresponse() as response:
            if response.status!=200:
                raise ValueError('GitHub release service returned HTTP '+str(response.status))
            if response.getheader('Content-Encoding','identity').lower()!='identity':
                raise ValueError('Unsupported release response encoding')
            size=response.getheader('Content-Length')
            if size is not None and (not size.isdecimal() or len(size)>8 or int(size)>MAX_RESPONSE):
                raise ValueError('Oversized or invalid release response')
            return decode(response.read(MAX_RESPONSE+1))
    finally:
        conn.close()


def release_version(row,channel):
    if not isinstance(row,dict) or row.get('draft') is not False or type(row.get('prerelease')) is not bool:
        return None
    tag=row.get('tag_name')
    if not isinstance(tag,str) or not tag.startswith('v'):
        return None
    v=tag[1:]
    try:
        key=version_key(v)
    except ValueError:
        return None
    # Published releases use three-component versions; legacy two-component
    # versions are supported only as installed versions.
    if len(v.split('-')[0].split('.'))!=3 or row['prerelease']!=('-rc' in v):
        return None
    if channel=='stable' and row['prerelease']:
        return None
    assets=row.get('assets')
    if not isinstance(assets,list) or not ASSETS.issubset({
        a['name'] for a in assets if isinstance(a,dict) and isinstance(a.get('name'),str)
        and a.get('state')=='uploaded' and type(a.get('size')) is int and a['size']>0
    }):
        return None
    return key,v


def evaluate(installed,channel,document):
    current=version_key(installed)
    if channel=='stable':
        rows=[document]
    elif channel=='candidate' and isinstance(document,list) and len(document)<=20:
        rows=document
    else:
        raise ValueError('Invalid release list')
    valid=[v for row in rows if (v:=release_version(row,channel)) is not None]
    if not valid:
        raise ValueError('No supported complete release found')
    key,version=max(valid)
    return dict(schema=1,available=True,installed_version=installed,channel=channel,
                release_version=version,update_available=key>current,
                relation='newer' if key>current else 'same' if key==current else 'older',
                release_url='https://github.com/'+REPO+'/releases/tag/v'+version)


def check(installed,channel):
    try:
        version_key(installed)
        return evaluate(installed,channel,fetch_releases(channel))
    except (OSError,ValueError,TypeError,OverflowError,RecursionError,http.client.HTTPException):
        # Never echo arbitrary remote response bodies, URLs or exceptions.
        return dict(schema=1,available=False,installed_version=installed,channel=channel,
                    update_available=None,error='Release check unavailable; retry later')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--channel',choices=('stable','candidate'),default='stable')
    parser.add_argument('--installed',default=VERSION)
    parser.add_argument('--compare',nargs=2,metavar=('INSTALLED','CANDIDATE'))
    args=parser.parse_args()
    try:
        if args.compare:
            print(compare(*args.compare))
            return 0
        version_key(args.installed)
    except ValueError as exc:
        parser.error(str(exc))
    # This CLI owns its process; bound the complete request, including
    # DNS, TLS and a slowly streamed response, not just socket inactivity.
    def deadline(_signal,_frame):
        raise TimeoutError('Release check deadline exceeded')
    previous=signal.signal(signal.SIGALRM,deadline)
    try:
        signal.alarm(15)
        result=check(args.installed,args.channel)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM,previous)
    print(json.dumps(result,indent=2))
    return 0 if result['available'] else 1


if __name__=='__main__':
    sys.exit(main())
