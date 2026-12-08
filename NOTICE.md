# Notices

HMIS is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License version 3 (see `license.txt`).

Copyright (c) 2026 itgeektz and HMIS contributors.

## Incorporated work

HMIS includes code adapted from the following projects. Their copyright notices are kept
in the files taken from them, and changes are recorded in the git history of this repository.

| Project | Upstream | Copyright | Licence | Where in HMIS |
|---|---|---|---|---|
| Frappe Health / Marley Health (`healthcare` app) | https://github.com/frappe/health | earthians Health Informatics Pvt. Ltd. and contributors | GPL-3.0 | `hmis/healthcare/` and the modules it defines |
| hms_tz | https://github.com/itgeektz/hms_tz_p (from Aakvatech) | Aakvatech and contributors | MIT | `hmis/hms_tz/`, `hmis/nhif/` |
| regency | https://github.com/itgeektz/regency_p (from Aakvatech) | Aakvatech and contributors | MIT | `hmis/regency/` |

The MIT licence of hms_tz and regency requires that their copyright notice and permission
notice are kept with the code:

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software
> and associated documentation files (the "Software"), to deal in the Software without
> restriction, including without limitation the rights to use, copy, modify, merge, publish,
> distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the
> Software is furnished to do so, subject to the following conditions: The above copyright notice
> and this permission notice shall be included in all copies or substantial portions of the
> Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

## Trademarks

"Frappe", "ERPNext" and "Frappe Health" are trademarks of their owners. HMIS is not endorsed by
them and does not use their names or logos for its own branding.

## Running HMIS as a service

GPL-3.0 obligations are triggered by distributing copies. Hosting HMIS for customers (SaaS) is
not distribution. Installing it on a customer's servers is, and then the full corresponding source
must be offered to that customer under GPL-3.0. Apps licensed under AGPL-3.0 (for example Frappe
CRM or Helpdesk) are different: if modified and offered over a network, their source must be
offered to users.
