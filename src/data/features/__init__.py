"""Feature specs (separation spec 2.1): what turns a loaded dataset's units into features and
strata, and which hypotheses it offers.

    base      the FeatureSpec protocol and the registry
    presets   the built-in feature specs, one default per built-in adapter
    load      feature specs read from definitions: embedded in a v1 stored adapter, or stored
              on their own (featurespec.yaml)
    build     feature-spec drafts: validation, previews, publishing (layer 4)
"""
