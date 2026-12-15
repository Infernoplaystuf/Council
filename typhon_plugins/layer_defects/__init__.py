"""
typhon.layer_defects — Layer defects, a built-in Typhon plugin (Andy,
15 December 2026: "a plugin similar to the classifier model inside of
peregrine to annotate defects in print layers ... use napari for the
annotations"; and "link two basler cameras together to have the same
annotations so I draw on one and it applies to the other").

Paint defect classes over print-layer pictures in napari (its own
process), train a pixel model on the paint, and mark defects on new
layers. Its manifest is plugin.json; its object is plugin.py's
LayerDefectsPlugin; docs/typhon_layer_defects.md says how to use it.
"""
