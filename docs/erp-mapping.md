# ERP Mapping Guide (SAP PP & Epicor Kinetic)

ShopFloor Planner can be populated from standard ERP exports (`xlsx` or `csv`) used in make-to-order manufacturing:

| ShopFloor Planner Table | SAP S/4HANA / ECC (PP / MM / SD) | Epicor Kinetic |
| --- | --- | --- |
| `orders` | Sales Orders + Production Orders (`VBAK/VBAP`, `AUFK/AFKO`, `COOIS`) | `OrderHed / OrderDtl` + `JobHead` (Job Entry / Scheduling Board) |
| `items` | Material Master + Stock (`MARA/MARC`, `MARD`, `MB52`) | `Part / PartPlant / PartWhse` (Time Phase / Stock Status) |
| `bom` | Multi-Level BOM (`MAST / STKO / STPO`, `CS12`) | `PartMtl / JobMtl` (Engineering Workbench / Indented BOM) |
| `suppliers` | Vendor Master & Evaluation (`LFA1`, `ME65`) | `Vendor` + Supplier Performance Scorecard BAQ |
| `purchase_orders` | Open Purchase Orders (`EKKO / EKPO / EKET`, `ME2N`) | `POHeader / PODetail / PORel` (Open PO Lines BAQ) |
| `work_centers` | Work Centres & Capacities (`CRHD / KAKO`, `CM01`) | `ResourceGroup / Resource` |
| `routings` | Routings (`PLKO / PLPO`, `CA03`) | `PartOpr / JobOper` |
| `capacity_calendar` | Factory Calendar / Shift Exceptions (`SCAL`, `IR02`) | `ProdCal / ResourceCal` |
| `operators` & `skills` | HR Qualifications Matrix (`PA0001`, `PPPM`) | `EmpBasic` + Employee Capabilities / Training Matrix |
| `shift_log` & `hourly_output` | Production Confirmations (`AFRU`, `CO11N / CO14`) | `LaborDtl` (MES / Time & Expense Entry) |
| `quality_events` | Quality Notifications & Inspection Lots (`QMEL / QALS`, `QM03`) | `NonConf / DMRHead / InspResults` |
| `erp_variances` | COGI Backflush Errors + Order Variances (`COGI`, `KKS2`, `COOIS`) | Job Closing / WIP Reconciliation & Labour Edit Report |

## Exporting & Refreshing

- Use `shopfloor_powerquery_tables.xlsx` (from **Data & Exports**) when connecting **Excel Power Query** or **Power BI** dashboards directly to planner outputs — every output sheet is formatted as a clean Excel `ListObject` (`tbl_alerts`, `tbl_master_schedule`, `tbl_tradeoff_matrix`, etc.) with no merged title banners.
