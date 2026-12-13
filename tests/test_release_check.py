import http.client
import json
import unittest
from unittest.mock import MagicMock,patch
import release_check as rc


def release(version,**overrides):
    return dict(dict(tag_name='v'+version,draft=False,prerelease='-rc' in version,
                     assets=[dict(name=n,state='uploaded',size=10) for n in sorted(rc.ASSETS)]),**overrides)


class ReleaseCheckTests(unittest.TestCase):
    def test_version_order_and_legacy(self):
        self.assertEqual(rc.compare('0.6','1.0.0-rc1'),'new')
        self.assertEqual(rc.compare('1.16.0-rc2','1.16.0-rc10'),'new')
        self.assertEqual(rc.compare('1.16.0-rc10','1.16.0'),'new')
        self.assertEqual(rc.compare('1.16.0','1.16.0-rc10'),'older')
        self.assertEqual(rc.compare('1.16','1.16.0'),'same')
        self.assertEqual(rc.compare('none','1.16.0'),'new')
        for value in ('1.16.0-rc0','1.16.0-beta1','1.16.0;id','v1.16.0','1.'+'9'*100):
            with self.subTest(value=value),self.assertRaises(ValueError):
                rc.version_key(value)

    def test_stable_channel_never_offers_rc_or_downgrade(self):
        stable=rc.evaluate('1.16.0-rc1','stable',release('1.15.1'))
        self.assertEqual(stable['relation'],'older')
        self.assertFalse(stable['update_available'])
        with self.assertRaises(ValueError):
            rc.evaluate('1.15.1','stable',release('1.16.0-rc1'))

    def test_candidate_uses_version_not_list_order(self):
        rows=[release('1.16.0-rc2'),release('1.15.1'),
              release('1.16.0-rc10'),release('1.17.0',draft=True),
              release('1.18.0',assets=[])]
        result=rc.evaluate('1.16.0-rc1','candidate',rows)
        self.assertEqual(result['release_version'],'1.16.0-rc10')
        self.assertTrue(result['update_available'])
        self.assertEqual(result['release_url'],'https://github.com/Boubik/AdaptiveSQM/releases/tag/v1.16.0-rc10')
        rows.append(release('1.16.0'))
        self.assertEqual(rc.evaluate('1.16.0','candidate',rows)['relation'],'same')

    def test_untrusted_urls_and_fields_not_exported(self):
        result=rc.evaluate('1.15.1','stable',release('1.16.0',
                           html_url='https://untrusted.invalid',body='private arbitrary markup'))
        self.assertNotIn('untrusted',json.dumps(result))
        self.assertNotIn('markup',json.dumps(result))
        for row in (release('1.16.0',draft=0),release('1.16.0',prerelease=True),
                    release('1.16.0',assets=[{'name':[]}]),release('1.16.0',assets=[dict(name=n,state='new',size=10) for n in rc.ASSETS]),release('1.16.0/other')):
            with self.assertRaises(ValueError):
                rc.evaluate('1.15.1','stable',row)

    def test_bounded_and_duplicate_json(self):
        for body in (b' '* (rc.MAX_RESPONSE+1),b'{"tag_name":"a","tag_name":"b"}',b'not JSON'):
            with self.assertRaises(ValueError):
                rc.decode(body)

    def mock_connection(self,body,status=200,length=None,encoding='identity'):
        conn=MagicMock()
        response=conn.getresponse.return_value.__enter__.return_value
        response.status=status
        response.getheader.side_effect=lambda name,default=None: (
            length if name=='Content-Length' else encoding if name=='Content-Encoding' else default)
        response.read.return_value=body
        return conn,response

    def test_fixed_tls_request_no_credentials_or_redirects(self):
        data=json.dumps(release('1.16.0')).encode()
        conn,response=self.mock_connection(data,length=str(len(data)))
        with patch.object(rc.http.client,'HTTPSConnection',return_value=conn) as connect:
            self.assertEqual(rc.fetch_releases('stable')['tag_name'],'v1.16.0')
        self.assertEqual(connect.call_args.args,('api.github.com',))
        self.assertEqual(connect.call_args.kwargs['timeout'],5)
        context=connect.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode,rc.ssl.CERT_REQUIRED)
        self.assertEqual(conn.request.call_args.args,('GET','/repos/Boubik/AdaptiveSQM/releases/latest'))
        self.assertNotIn('Authorization',conn.request.call_args.kwargs['headers'])
        response.read.assert_called_once_with(rc.MAX_RESPONSE+1)
        conn.close.assert_called_once()

    def test_invalid_http_and_response_size_fail_closed(self):
        for args in (dict(status=302),dict(status=403),dict(length=str(rc.MAX_RESPONSE+1)),
                     dict(encoding='gzip'),dict(length='invalid')):
            conn,response=self.mock_connection(b'{}',**args)
            with self.subTest(args=args),patch.object(rc.http.client,'HTTPSConnection',return_value=conn):
                result=rc.check('1.15.1','stable')
                self.assertFalse(result['available'])
                self.assertIsNone(result['update_available'])
                response.read.assert_not_called()
                conn.close.assert_called_once()

    def test_cli_arms_and_cancels_total_deadline(self):
        with patch.object(rc.sys,'argv',['release_check.py']),patch.object(rc.signal,'signal') as handler,patch.object(rc.signal,'alarm') as alarm,patch.object(rc,'check',return_value={'available':True}),patch('builtins.print'):
            self.assertEqual(rc.main(),0)
        self.assertEqual([c.args for c in alarm.call_args_list],[(15,),(0,)])
        self.assertEqual(handler.call_count,2)

    def test_candidate_request_is_bounded_and_failure_is_unknown(self):
        conn,response=self.mock_connection(b'[]')
        with patch.object(rc.http.client,'HTTPSConnection',return_value=conn):
            self.assertFalse(rc.check('1.15.1','candidate')['available'])
            self.assertEqual(conn.request.call_args.args[1],'/repos/Boubik/AdaptiveSQM/releases?per_page=20')
        with patch.object(rc,'fetch_releases',side_effect=TimeoutError('private network details')):
            result=rc.check('1.15.1','stable')
            self.assertIsNone(result['update_available'])
            self.assertNotIn('private',json.dumps(result))

if __name__=='__main__': unittest.main()
