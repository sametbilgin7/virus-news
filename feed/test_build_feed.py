import unittest
from build_feed import figures, find_countries, disease, parse_list, parse_detail, rss, text

class FeedTests(unittest.TestCase):
    def f(self, s): r = figures(s); return r and (r['cases'], r['deaths'])
    def test_figures(self):
        self.assertEqual(self.f('DRC has reported a total of 13 759 confirmed cases, including 6 917 related deaths (from data).'), (13759, 6917))
        self.assertEqual(self.f('reported three confirmed cases, including one death, of MERS'), (3, 1))
        self.assertEqual(self.f('10 MERS cases, including one fatality, have been reported'), (10, 1))
        self.assertEqual(self.f('The country registered 354 cases from Tashkent, including 24 deaths, between'), (354, 24))
    def test_figures_stay_empty_when_unclear(self):
        for s in ('over 3 million cases of dengue and over 2 000 deaths', 'Of the seven cases, five have died', 'There were 20 cases. Another area had unrest, including 5 deaths.'):
            self.assertIsNone(self.f(s), s)
    def test_countries(self):
        self.assertEqual(find_countries('Democratic Republic of the Congo and Nigeria'), ['CD', 'NG'])
        self.assertEqual(find_countries('Guinea-Bissau, Equatorial Guinea, Niger'), ['GW', 'GQ', 'NE'])
        self.assertEqual(find_countries('Tell us about it'), [])
        self.assertEqual(find_countries('Wales, and Northern Ireland; New Mexico'), ['GB', 'US'])
        self.assertEqual(find_countries('Nipah virus infection-India'), ['IN'])
        self.assertEqual(find_countries('Loss of U.S. Measles Status in Guinea-Bissau'), ['US', 'GW'])
    def test_disease(self):
        self.assertEqual(disease('Influenza A(H5N1) – Multi-country'), 'avian-flu')
        self.assertIsNone(disease('Something new'))
    def test_markup(self):
        card = '<div data-component-id="zika:card"><span data-component-id="ui_suite_bootstrap:badge">Active</span><a href="/en/public-health-events/2026-EIP-1/2026-12-01" hreflang="en">Cholera &amp; X</a></div>'
        self.assertEqual(parse_list(card)[0] | {'url': ''}, dict(id='2026-eip-1', date='2026-12-01', url='', title='Cholera & X', badges=['Active']))
        self.assertEqual(parse_detail('<div id="main-content"><h2 id="a">Key facts<svg>x</svg></h2><p>One.</p><a>Back to threats overview</a><h2>ECDC assessment</h2><p>Low.</p>'), ('One.', 'Low.'))
        self.assertEqual(text('<p>lo<b>cal</b> .</p>'), 'local.')

class SourceTests(unittest.TestCase):
    def test_rss_and_atom(self):
        a = rss('<item><title><![CDATA[A &amp; B]]></title><pubDate>Wed, 16 Dec 2026 05:00:00 GMT</pubDate><link>https://x/1</link></item>')[0]
        b = rss('<entry><title>C</title><updated>2026-12-24T14:00:03+00:00</updated><link rel="alternate" href="https://x/2"/></entry>')[0]
        self.assertEqual((a['title'], a['date'], a['url']), ('A & B', '2026-12-16', 'https://x/1'))
        self.assertEqual((b['title'], b['date'], b['url']), ('C', '2026-12-24', 'https://x/2'))

unittest.main()
