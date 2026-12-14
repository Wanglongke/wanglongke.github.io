MathJax 2.7.5
=============

This directory is a self-hosted copy of MathJax 2.7.5, taken from the
MathJax distribution bundled with Jupyter Notebook 5.7.8.

MathJax is Copyright (c) 2009-2018 The MathJax Consortium and is
licensed under the Apache License, Version 2.0:
https://www.apache.org/licenses/LICENSE-2.0

The site uses the `TeX-AMS-MML_HTMLorMML-full` configuration. The bundled
distribution only contains the STIX-Web fonts, so `_includes/head.html`
configures HTML-CSS output to use STIX (`preferredFont: "STIX"`).

Keeping MathJax in the repository avoids depending on an external CDN,
which is unreliable in some networks and was the cause of the missing
formulas.
