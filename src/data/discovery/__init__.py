"""Discovery modules (discovery spec section 2): objects that propose learned features from
discovery data, implementing `data.adapters.utils.discovery.DiscoveryModule`.

This package depends on that contract only; `data.adapters` never imports it. The service looks
a module up in `registry` and passes the instance in. There is no production module yet;
`testing` holds the test doubles of section 11.1.
"""
