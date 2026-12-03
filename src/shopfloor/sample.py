"""Deterministic fictional dataset for an order-to-make plant: Northstar Custom Signs & Graphics."""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from shopfloor.models import Dataset, Settings, normalize
from shopfloor.sample_kaizen import add_kaizen
from shopfloor.sample_orders import add_order_promise_sample
from shopfloor.sample_pnl import add_pnl


def build_sample() -> Dataset:
    s = Settings(
        company="Northstar Custom Signs & Graphics",
        as_of_date=date(2026, 11, 23),  # Monday morning planning snapshot
        currency="$",
        horizon_weeks=8,
        ot_multiplier=1.5,
        subcontract_markup=1.35,
        target_otd_pct=95.0,
        target_fpy_pct=97.0,
        target_attainment_pct=95.0,
        target_productivity_pct=96.0,
        max_util_pct=92.0,
        past_due_arrival_days=6,
        erp_max_age_days=3,
        shop_day_start_hour=6.0,
        shop_now_hour=12.0,
        levelling_min_priority=3,
        levelling_min_slack_days=7,
        levelling_defer_fraction=0.60,
        levelling_max_defer_days=8,
        levelling_safety_buffer_days=5,
        rebalance_assist_factor=0.35,
        overtime_trigger="late_or_risk",
        overtime_risk_buffer_days=2,
        frozen_days=3,
    )
    d0 = s.as_of_date
    day = lambda k: (d0 + timedelta(days=k)).isoformat()  # noqa: E731

    # 1. Suppliers (100% fictional)
    suppliers = pd.DataFrame(
        [
            ("SUP-01", "Boreal Aluminum Extrusions", "Extrusions", "CA", 12, 94.5, 420, True, "Net 45"),
            ("SUP-02", "Beacon Optoelectronics", "LED & Power", "US", 28, 86.0, 1150, True, "Net 30"),
            ("SUP-03", "Lumina Power Systems", "LED & Power", "CA", 24, 88.5, 780, True, "Net 45"),
            ("SUP-04", "Crestline Cast Acrylics", "Substrates", "CA", 8, 96.0, 310, True, "Net 45"),
            ("SUP-05", "Zenith Powder & Coatings", "Coatings", "CA", 6, 97.2, 250, False, "Net 30"),
            ("SUP-06", "Harbour Steel & Fasteners", "Structural", "CA", 9, 93.0, 520, True, "Net 45"),
            ("SUP-07", "Solstice Outdoor Displays", "Displays", "KR", 35, 81.5, 1650, True, "Net 30"),
            ("SUP-08", "Cascadia Graphic Films", "Print Media", "US", 10, 91.0, 640, True, "Net 45"),
            ("SUP-09", "Timberline Industrial Crating", "Packaging", "CA", 5, 98.0, 180, False, "Net 30"),
            ("SUP-10", "Northern Wire & Harness", "Electrical", "CA", 14, 90.5, 890, True, "Net 45"),
            ("SUP-11", "Apex Sheet Metal Supply", "Sheet Metal", "CA", 7, 95.5, 390, True, "Net 45"),
            ("SUP-12", "Prism UV Inks & Media", "Print Media", "CA", 7, 94.0, 410, True, "Net 30"),
        ],
        columns=[
            "supplier_id", "name", "category", "country", "lead_time_days",
            "otd_pct", "quality_ppm", "expedite_capable", "payment_terms",
        ],
    )

    # 2. Items: Level 0 Finished MTO Products, Level 1 Routed Sub-assemblies, Level 2 Purchased Parts
    items = pd.DataFrame(
        [
            # Level 0 Finished MTO Families
            ("FG-PYLON-8M", "8m Illuminated Double-Sided Pylon Sign", "Make", "EA", 5, 6800, 0, 0, False, "", 0, 0),
            ("FG-CHAN-SET", "Halo-Lit LED Channel Letter Storefront Set", "Make", "SET", 4, 2450, 0, 0, False, "", 0, 0),
            ("FG-TOTEM-55", "55-in Outdoor Interactive Digital Totem", "Make", "EA", 5, 7900, 0, 0, False, "", 0, 0),
            ("FG-ROLL-KIT", "Retail Campaign Large-Format Print & Frame Kit", "Make", "KIT", 3, 780, 0, 0, False, "", 0, 0),
            ("FG-WAY-PKG", "Architectural Modular Wayfinding Sign Package", "Make", "SET", 4, 1650, 0, 0, False, "", 0, 0),
            # Level 1 Sub-Assemblies (Make — each has explicit shop routings!)
            ("SUB-CAB-ALU", "Welded Extruded Aluminum Sign Cabinet", "Make", "EA", 3, 1450, 1, 0, False, "", 0, 0),
            ("SUB-STL-BASE", "Structural Steel Anchor Column & Baseplate", "Make", "EA", 3, 1280, 1, 0, False, "", 0, 0),
            ("SUB-LED-TRAY", "Pre-Wired High-Output LED Light Tray", "Make", "EA", 2, 820, 2, 2, False, "", 0, 0),
            ("SUB-FACE-PC", "UV-Printed Polycarbonate Sign Face Pair", "Make", "SET", 2, 640, 1, 0, False, "", 0, 0),
            ("SUB-CHAN-CAN", "CNC-Routed & Formed Aluminum Letter Cans", "Make", "SET", 2, 790, 1, 0, False, "", 0, 0),
            ("SUB-TOT-CHASS", "Weatherproof IP65 Totem Enclosure Chassis", "Make", "EA", 3, 1720, 1, 0, False, "", 0, 0),
            ("SUB-WAY-BLADE", "Powder-Coated Wayfinding Extrusion Blades", "Make", "SET", 2, 540, 2, 0, False, "", 0, 0),
            # Level 2 Purchased Materials & Long-Lead Parts (Buy)
            ("BUY-EXT-200", "200mm Heavy Sign Cabinet Aluminum Extrusion (6m)", "Buy", "EA", 12, 185, 42, 12, False, "SUP-01", 350, 5),
            ("BUY-ALU-3MM", "3.0mm Architectural Aluminum Sheet 4x8", "Buy", "SHEET", 7, 142, 115, 25, False, "SUP-11", 250, 3),
            ("BUY-STL-HSS", "HSS Structural Steel Tube & Baseplate Kit", "Buy", "KIT", 9, 690, 10, 4, False, "SUP-06", 400, 4),
            ("BUY-ACR-CLR", "6mm Optical Cast Acrylic Sheet 4x8", "Buy", "SHEET", 8, 168, 95, 15, False, "SUP-04", 280, 3),
            ("BUY-PC-UV", "4.5mm UV-Stabilized Polycarbonate Face Sheet", "Buy", "SHEET", 8, 210, 28, 12, False, "SUP-04", 300, 3),
            ("BUY-LED-MOD", "IP68 Wide-Optic 24V LED Module String (50pc)", "Buy", "BOX", 28, 265, 20, 10, True, "SUP-02", 850, 12),
            ("BUY-DRV-240W", "UL Class-2 240W Outdoor Dimmable LED Driver", "Buy", "EA", 24, 148, 38, 10, True, "SUP-03", 650, 10),
            ("BUY-LCD-55HB", "55-in 3500-Nit Sunlight-Readable LCD Panel", "Buy", "EA", 35, 2950, 0, 2, True, "SUP-07", 1450, 14),
            ("BUY-MEDIA-3M", "Cast Polymeric Printable Vinyl & Overlaminate Roll", "Buy", "EA", 10, 340, 28, 8, False, "SUP-08", 320, 4),
            ("BUY-INK-UV", "CMYK+W Flexible UV Curable Ink Cartridge Set", "Buy", "SET", 7, 420, 20, 6, False, "SUP-12", 250, 3),
            ("BUY-PWD-ARC", "Architectural Fluoropolymer Powder Coat (20kg)", "Buy", "BOX", 6, 230, 22, 6, False, "SUP-05", 0, 0),
            ("BUY-HARN-UL", "UL Outdoor Disconnect & Wiring Harness Kit", "Buy", "KIT", 14, 135, 30, 8, False, "SUP-10", 420, 6),
            ("BUY-SNAP-FRM", "Anodized Snap-Edge Retail Poster Frame Profile", "Buy", "SET", 12, 96, 60, 20, False, "SUP-01", 350, 5),
            ("BUY-CRATE-HD", "Heat-Treated Export Shock-Mount Crate Kit", "Buy", "EA", 5, 195, 26, 8, False, "SUP-09", 0, 0),
        ],
        columns=[
            "item_id", "description", "item_type", "uom", "lead_time_days", "std_cost",
            "on_hand", "safety_stock", "long_lead", "primary_supplier_id", "expedite_fee", "expedite_save_days",
        ],
    )

    # 3. Multi-Level BOM (with consume_at_seq linking sub-assemblies to parent integration step)
    bom = pd.DataFrame(
        [
            # FG-PYLON-8M
            ("FG-PYLON-8M", "SUB-CAB-ALU", 1.0, 0.0, 70, "Main upper cabinet"),
            ("FG-PYLON-8M", "SUB-STL-BASE", 1.0, 0.0, 70, "Pylon structural mast"),
            ("FG-PYLON-8M", "SUB-LED-TRAY", 2.0, 0.0, 70, "Double-sided illumination"),
            ("FG-PYLON-8M", "SUB-FACE-PC", 1.0, 0.0, 70, "Printed polycarbonate faces"),
            ("FG-PYLON-8M", "BUY-CRATE-HD", 1.0, 0.0, 80, "Flatbed shipping crate"),
            # FG-CHAN-SET
            ("FG-CHAN-SET", "SUB-CHAN-CAN", 1.0, 0.0, 60, "Formed channel letter bodies"),
            ("FG-CHAN-SET", "BUY-ACR-CLR", 2.0, 5.0, 20, "Laser-cut halo acrylic backs"),
            ("FG-CHAN-SET", "BUY-LED-MOD", 1.5, 0.0, 60, "Internal LED illumination"),
            ("FG-CHAN-SET", "BUY-DRV-240W", 2.0, 0.0, 60, "Remote power supply pair"),
            ("FG-CHAN-SET", "BUY-HARN-UL", 1.0, 0.0, 60, "UL disconnect & raceway wiring"),
            ("FG-CHAN-SET", "BUY-CRATE-HD", 0.5, 0.0, 80, "Shared pallet crate"),
            # FG-TOTEM-55
            ("FG-TOTEM-55", "SUB-TOT-CHASS", 1.0, 0.0, 60, "Weatherproof kiosk body"),
            ("FG-TOTEM-55", "BUY-LCD-55HB", 1.0, 0.0, 60, "High-bright outdoor LCD"),
            ("FG-TOTEM-55", "BUY-DRV-240W", 2.0, 0.0, 60, "Internal thermal & display PSU"),
            ("FG-TOTEM-55", "BUY-HARN-UL", 1.0, 0.0, 60, "GFCI & data harness"),
            ("FG-TOTEM-55", "BUY-CRATE-HD", 1.0, 0.0, 80, "Vertical shock-mount crate"),
            # FG-ROLL-KIT
            ("FG-ROLL-KIT", "BUY-MEDIA-3M", 0.35, 4.0, 50, "Printed campaign graphic vinyl"),
            ("FG-ROLL-KIT", "BUY-INK-UV", 0.12, 0.0, 50, "UV ink consumption"),
            ("FG-ROLL-KIT", "BUY-ACR-CLR", 1.0, 3.0, 20, "Rigid graphic backer"),
            ("FG-ROLL-KIT", "BUY-SNAP-FRM", 1.0, 0.0, 70, "Snap-edge aluminum frame"),
            # FG-WAY-PKG
            ("FG-WAY-PKG", "SUB-WAY-BLADE", 1.0, 0.0, 50, "Extruded sign blades"),
            ("FG-WAY-PKG", "BUY-MEDIA-3M", 0.25, 3.0, 50, "Tactile & vinyl graphics"),
            ("FG-WAY-PKG", "BUY-ACR-CLR", 1.0, 2.0, 20, "Directory insert panel"),
            ("FG-WAY-PKG", "BUY-CRATE-HD", 0.5, 0.0, 80, "Protective pack"),
            # Level 1 -> Level 2 Sub-assembly BOMs
            ("SUB-CAB-ALU", "BUY-EXT-200", 4.0, 3.0, 20, "Perimeter cabinet extrusions"),
            ("SUB-CAB-ALU", "BUY-ALU-3MM", 3.0, 4.0, 20, "Internal gussets & dividers"),
            ("SUB-CAB-ALU", "BUY-PWD-ARC", 0.4, 0.0, 40, "Cabinet powder coat"),
            ("SUB-STL-BASE", "BUY-STL-HSS", 1.0, 0.0, 20, "Steel column & anchor kit"),
            ("SUB-STL-BASE", "BUY-PWD-ARC", 0.3, 0.0, 40, "Primer & topcoat"),
            ("SUB-LED-TRAY", "BUY-ALU-3MM", 1.5, 2.0, 20, "Reflective LED mounting pan"),
            ("SUB-LED-TRAY", "BUY-LED-MOD", 1.0, 0.0, 60, "24V LED string"),
            ("SUB-LED-TRAY", "BUY-DRV-240W", 1.0, 0.0, 60, "240W dimmable driver"),
            ("SUB-LED-TRAY", "BUY-HARN-UL", 0.5, 0.0, 60, "Internal tray harness"),
            ("SUB-FACE-PC", "BUY-PC-UV", 2.0, 5.0, 20, "Twin polycarbonate faces"),
            ("SUB-FACE-PC", "BUY-MEDIA-3M", 0.4, 3.0, 50, "Translucent diffused film"),
            ("SUB-FACE-PC", "BUY-INK-UV", 0.15, 0.0, 50, "Day/night double-strike UV ink"),
            ("SUB-CHAN-CAN", "BUY-ALU-3MM", 2.5, 5.0, 20, "Letter backs & coil returns"),
            ("SUB-CHAN-CAN", "BUY-PWD-ARC", 0.25, 0.0, 40, "Return colour coat"),
            ("SUB-TOT-CHASS", "BUY-ALU-3MM", 4.0, 4.0, 20, "CNC formed kiosk skin"),
            ("SUB-TOT-CHASS", "BUY-STL-HSS", 0.5, 0.0, 30, "Internal security frame"),
            ("SUB-TOT-CHASS", "BUY-PWD-ARC", 0.45, 0.0, 40, "Textured architectural finish"),
            ("SUB-WAY-BLADE", "BUY-EXT-200", 2.0, 2.0, 20, "Modular blade extrusions"),
            ("SUB-WAY-BLADE", "BUY-PWD-ARC", 0.25, 0.0, 40, "Matte bronze/slate finish"),
        ],
        columns=["parent_item", "component_item", "qty_per", "scrap_pct", "consume_at_seq", "notes"],
    )

    # 4. Customer Make-to-Order Jobs (with WIP current_op_pct_complete & actual_finish_date on Completed)
    orders = pd.DataFrame(
        [
            ("CO-2401", "Maplecrest Retail Group", "Flagship Plaza Twin Pylons", "FG-PYLON-8M", "Pylon Sign", "Midnight Navy", 2, 1, day(-18), day(-10), True, day(-5), day(11), None, 28500, 650, "In progress", 70, 55.0, "Sub-assemblies complete; 55% through final integration"),
            ("CO-2402", "Cedarview Transit Authority", "BRT Station Wayfinding Phase 1", "FG-WAY-PKG", "Wayfinding", "Transit Slate", 6, 2, day(-16), day(-8), True, day(-4), day(13), None, 19800, 400, "In progress", 50, 40.0, "Blades coated; 40% through UV graphics"),
            ("CO-2403", "Pinehurst Grocery Co", "Regional Storefront Rebrand (8 Sites)", "FG-CHAN-SET", "Channel Letters", "Forest Green", 8, 1, day(-14), day(-6), True, day(-2), day(11), None, 36400, 750, "Released", 10, 0.0, "Installers scheduled Dec 4"),
            ("CO-2404", "Vanguard Coffee Roasters", "Holiday Promo Window Rollout", "FG-ROLL-KIT", "Retail Rollout", "Warm Espresso", 28, 2, day(-12), day(-5), True, day(0), day(9), None, 34900, 550, "Released", 10, 0.0, "High-volume UV print run across both presses"),
            ("CO-2405", "Silverline Regional Rail", "Concourse Passenger Digital Totems", "FG-TOTEM-55", "Digital Totem", "Transit Slate", 4, 1, day(-20), day(-7), True, day(0), day(17), None, 54000, 950, "Released", 10, 0.0, "Gated by 55-in outdoor LCD PO-8804"),
            ("CO-2406", "Harbourfront Health Network", "Hospital Campus Exterior Wayfinding", "FG-WAY-PKG", "Wayfinding", "Standard White", 9, 3, day(-11), day(-4), True, day(0), day(29), None, 26800, 250, "Released", 10, 0.0, "Released early; has 2+ weeks slack"),
            ("CO-2407", "Cobalt EV Charging", "Highway Hub Illuminated Canopies", "FG-CHAN-SET", "Channel Letters", "Midnight Navy", 6, 2, day(-10), day(-3), True, day(1), day(12), None, 27900, 550, "Open", 10, 0.0, "Shares Midnight Navy coat with CO-2401"),
            ("CO-2408", "Bluewater Mall Properties", "Atrium Seasonal Campaign Kit", "FG-ROLL-KIT", "Retail Rollout", "Standard White", 26, 3, day(-9), day(-2), True, day(0), day(32), None, 27500, 200, "Released", 10, 0.0, "Released early; candidate to level later"),
            ("CO-2409", "Summit Trail Hospitality", "Resort Highway Entry Pylons", "FG-PYLON-8M", "Pylon Sign", "Warm Espresso", 3, 1, day(-15), day(-3), True, day(2), day(18), None, 42600, 800, "Open", 10, 0.0, "Needs dimmable LED drivers PO-8809"),
            ("CO-2410", "Kestrel Sports Arena", "VIP Gate Illuminated Fascia Set", "FG-CHAN-SET", "Channel Letters", "Crimson Red", 6, 2, day(-8), day(0), True, day(2), day(14), None, 23500, 600, "Open", 10, 0.0, "Season opener deadline"),
            ("CO-2411", "Redwood Financial Plaza", "Tower Lobby & Plaza Totems", "FG-TOTEM-55", "Digital Totem", "Midnight Navy", 3, 2, day(-7), day(5), False, day(4), day(29), None, 41200, 600, "Open", 10, 0.0, "Customer architectural proof sign-off pending"),
            ("CO-2412", "Boreal Home Improvement", "Winter Aisle Header Print Rollout", "FG-ROLL-KIT", "Retail Rollout", "Forest Green", 32, 3, day(-6), day(0), True, day(1), day(36), None, 37200, 250, "Released", 10, 0.0, "Released early; can batch Forest Green"),
            ("CO-2413", "Aurora Civic Centre", "Library & Arts Precinct Wayfinding", "FG-WAY-PKG", "Wayfinding", "Transit Slate", 7, 3, day(-5), day(1), True, day(2), day(35), None, 23100, 300, "Released", 10, 0.0, "Flexible municipal order; candidate to level"),
            ("CO-2414", "Clearwater Municipal Parks", "Trailhead Solar Pylon & Directory", "FG-PYLON-8M", "Pylon Sign", "Forest Green", 2, 2, day(-4), day(1), True, day(3), day(18), None, 29000, 500, "Open", 10, 0.0, "Requires structural weld inspection"),
            ("CO-2415", "Maplecrest Retail Group", "Phase 2 Suburban Storefront Letters", "FG-CHAN-SET", "Channel Letters", "Forest Green", 7, 3, day(-3), day(2), True, day(6), day(33), None, 31800, 350, "Open", 10, 0.0, "Follow-on store rollout"),
            ("CO-2416", "Cedarview Transit Authority", "Park-and-Ride Totem Pair", "FG-TOTEM-55", "Digital Totem", "Transit Slate", 2, 2, day(-2), day(2), True, day(6), day(32), None, 27400, 500, "Open", 10, 0.0, "Phase 2 digital totems"),
            ("CO-2400A", "Harbourfront Health Network", "Clinic Entrance Channel Letters", "FG-CHAN-SET", "Channel Letters", "Standard White", 4, 2, day(-32), day(-26), True, day(-22), day(-4), day(-5), 18200, 0, "Completed", 90, 0.0, "Shipped 1 day early"),
            ("CO-2400B", "Vanguard Coffee Roasters", "Autumn Cafe Graphics Kit", "FG-ROLL-KIT", "Retail Rollout", "Warm Espresso", 18, 3, day(-28), day(-23), True, day(-19), day(-2), day(-1), 22100, 0, "Completed", 90, 0.0, "Shipped 1 day late due to courier"),
        ],
        columns=[
            "order_id", "customer", "project_name", "item_id", "product_family", "colour_group",
            "qty", "priority", "order_date", "design_ready_date", "design_approved",
            "planned_release_date", "due_date", "actual_finish_date", "sell_price", "penalty_per_day",
            "status", "from_seq", "current_op_pct_complete", "notes",
        ],
    )

    # 5. Open Purchase Orders
    purchase_orders = pd.DataFrame(
        [
            ("PO-8801", 1, "SUP-01", "BUY-EXT-200", "", 36, 182.0, day(-14), day(3), True, 350, 3),
            ("PO-8802", 1, "SUP-11", "BUY-ALU-3MM", "", 60, 140.0, day(-10), day(2), True, 250, 2),
            ("PO-8803", 1, "SUP-06", "BUY-STL-HSS", "CO-2409", 4, 685.0, day(-12), day(4), True, 400, 3),
            ("PO-8804", 1, "SUP-07", "BUY-LCD-55HB", "CO-2405", 4, 2950.0, day(-24), day(11), True, 1450, 9),
            ("PO-8805", 1, "SUP-07", "BUY-LCD-55HB", "CO-2411", 3, 2950.0, day(-10), day(12), True, 1200, 7),
            ("PO-8806", 1, "SUP-02", "BUY-LED-MOD", "", 24, 265.0, day(-22), day(-3), True, 750, 4),   # Past due!
            ("PO-8807", 1, "SUP-02", "BUY-LED-MOD", "", 30, 260.0, day(-8), day(9), True, 850, 5),
            ("PO-8808", 1, "SUP-03", "BUY-DRV-240W", "CO-2403", 18, 148.0, day(-18), day(1), True, 550, 1),
            ("PO-8809", 1, "SUP-03", "BUY-DRV-240W", "CO-2409", 24, 148.0, day(-11), day(13), True, 900, 9),
            ("PO-8810", 1, "SUP-04", "BUY-ACR-CLR", "", 45, 166.0, day(-7), day(2), True, 280, 2),
            ("PO-8811", 1, "SUP-04", "BUY-PC-UV", "", 20, 210.0, day(-6), day(3), True, 300, 2),
            ("PO-8812", 1, "SUP-08", "BUY-MEDIA-3M", "", 25, 338.0, day(-8), day(2), True, 320, 2),
            ("PO-8813", 1, "SUP-10", "BUY-HARN-UL", "", 22, 135.0, day(-11), day(3), True, 420, 2),
            ("PO-8814", 1, "SUP-01", "BUY-SNAP-FRM", "", 50, 95.0, day(-9), day(3), True, 350, 2),
            ("PO-8815", 1, "SUP-05", "BUY-PWD-ARC", "", 16, 230.0, day(-4), day(3), False, 0, 0),
            ("PO-8816", 1, "SUP-09", "BUY-CRATE-HD", "", 24, 195.0, day(-3), day(3), False, 0, 0),
            ("PO-8817", 1, "SUP-01", "BUY-EXT-200", "", 45, 185.0, day(-2), day(8), False, 0, 0),    # Excess push-out lever
            ("PO-8818", 1, "SUP-03", "BUY-DRV-240W", "", 36, 148.0, day(-9), day(3), True, 500, 2),
            ("PO-8819", 1, "SUP-07", "BUY-LCD-55HB", "CO-2416", 2, 2950.0, day(-6), day(9), True, 900, 5),
        ],
        columns=[
            "po_number", "po_line", "supplier_id", "item_id", "order_id", "qty_open",
            "unit_price", "order_date", "promised_date", "expeditable", "expedite_cost", "days_saved_if_expedited",
        ],
    )

    # 6. Work Centres (data-driven campaign rules, subcontract lead times & weekly limits)
    work_centers = pd.DataFrame(
        [
            ("WC-01", "Pre-Press & CAD Nesting", "Pre-Press", 2, 1, 8.0, 5, 94.0, 58.0, 82.0, 16.0, "none", 1.0, False, 95.0, 0, 0.0, 2),
            ("WC-02", "CNC Routing & Laser Cut", "Fabrication", 2, 2, 8.0, 5, 90.0, 78.0, 108.0, 24.0, "family_colour", 0.60, True, 125.0, 3, 28.0, 2),
            ("WC-03", "Metal Forming & Welding", "Fabrication", 2, 2, 8.0, 5, 80.0, 82.0, 118.0, 28.0, "none", 1.0, True, 138.0, 4, 24.0, 3),
            ("WC-04", "Paint & Powder Coat Booth", "Finishing", 1, 2, 8.0, 5, 88.0, 74.0, 104.0, 20.0, "colour", 0.35, True, 120.0, 3, 20.0, 2),
            ("WC-05", "Large-Format UV Print & Lam", "Print", 2, 2, 8.0, 5, 84.0, 80.0, 112.0, 32.0, "colour", 0.35, True, 130.0, 2, 32.0, 2),
            ("WC-06", "Electrical & LED Assembly", "Assembly", 2, 2, 8.0, 5, 91.0, 68.0, 96.0, 24.0, "none", 1.0, False, 110.0, 0, 0.0, 2),
            ("WC-07", "Final Assembly & QA Burn-In", "Assembly", 2, 2, 8.0, 5, 92.0, 66.0, 94.0, 24.0, "none", 1.0, False, 105.0, 0, 0.0, 2),
            ("WC-08", "Crating & Shipping Dock", "Shipping", 2, 1, 8.0, 5, 95.0, 54.0, 76.0, 16.0, "none", 1.0, False, 85.0, 0, 0.0, 2),
        ],
        columns=[
            "wc_id", "name", "department", "machines", "shifts_per_day", "hours_per_shift",
            "days_per_week", "efficiency_pct", "hourly_rate", "ot_hourly_rate", "max_ot_hours_week",
            "campaign_mode", "campaign_setup_factor", "subcontract_capable", "subcontract_rate_hr",
            "subcontract_lead_days", "subcontract_max_hrs_week", "min_operators_shift",
        ],
    )

    # 7. Routings: Sub-Assembly Routings (SUB-*) + Top-Level Product Family Routings (with max_parallel!)
    routings = pd.DataFrame(
        [
            # --- Level 1 Sub-Assembly Routings (scheduled into real shop capacity!) ---
            ("SUB-CAB-ALU", 20, "WC-02", "CNC extrusion mitre & gusset cut", 1.2, 2.8, 2.8, 1, 0),
            ("SUB-CAB-ALU", 30, "WC-03", "Aluminum sign cabinet MIG welding", 1.8, 7.5, 8.5, 1, 0),
            ("SUB-CAB-ALU", 40, "WC-04", "Cabinet fluoropolymer powder coat", 2.4, 2.8, 2.8, 1, 1),
            ("SUB-STL-BASE", 20, "WC-02", "Baseplate & column plasma/saw cut", 1.0, 2.0, 2.0, 1, 0),
            ("SUB-STL-BASE", 30, "WC-03", "Structural steel mast welding", 1.5, 6.0, 6.8, 1, 0),
            ("SUB-STL-BASE", 40, "WC-04", "Zinc primer & architectural coat", 1.8, 2.0, 2.0, 1, 1),
            ("SUB-LED-TRAY", 20, "WC-02", "Reflective LED pan routing", 0.8, 0.8, 0.8, 2, 0),
            ("SUB-LED-TRAY", 60, "WC-06", "Pre-wire LED modules & 240W driver", 1.0, 3.2, 3.5, 2, 0),
            ("SUB-FACE-PC", 20, "WC-02", "Polycarbonate face panel trim", 0.8, 1.0, 1.0, 2, 0),
            ("SUB-FACE-PC", 50, "WC-05", "Day/night double-strike UV face print", 2.0, 4.2, 3.8, 1, 0),
            ("SUB-CHAN-CAN", 20, "WC-02", "Router aluminum letter backs", 1.2, 1.8, 1.8, 2, 0),
            ("SUB-CHAN-CAN", 30, "WC-03", "Channel return bending & clinching", 1.8, 4.5, 4.8, 2, 0),
            ("SUB-CHAN-CAN", 40, "WC-04", "Return trim & raceway spray coat", 2.6, 2.0, 2.0, 1, 1),
            ("SUB-TOT-CHASS", 20, "WC-02", "Precision laser cut & turret punch", 1.8, 4.5, 4.5, 1, 0),
            ("SUB-TOT-CHASS", 30, "WC-03", "IP65 kiosk TIG welding & grind", 2.2, 10.5, 11.5, 1, 0),
            ("SUB-TOT-CHASS", 40, "WC-04", "Textured architectural powder coat", 2.8, 3.8, 3.8, 1, 1),
            ("SUB-WAY-BLADE", 20, "WC-02", "Extrusion mitre & blade routing", 1.0, 1.4, 1.4, 2, 0),
            ("SUB-WAY-BLADE", 30, "WC-03", "Post & mounting bracket weld", 1.5, 2.8, 3.0, 1, 0),
            ("SUB-WAY-BLADE", 40, "WC-04", "Matte architectural blade coat", 2.5, 2.2, 2.2, 1, 1),
            # --- Level 0 Top-Level Finished Product Routings ---
            # Pylon Sign (SUB-CAB-ALU, SUB-STL-BASE, SUB-LED-TRAY, SUB-FACE-PC feed seq 70)
            ("Pylon Sign", 10, "WC-01", "Structural CAD & CNC nesting", 1.5, 2.5, 2.5, 1, 0),
            ("Pylon Sign", 70, "WC-07", "Pylon cabinet integration & UL hipot test", 1.5, 6.5, 7.0, 1, 0),
            ("Pylon Sign", 80, "WC-08", "Heavy flatbed crating & load-out", 1.0, 3.0, 3.5, 1, 0),
            # Channel Letters (SUB-CHAN-CAN feeds seq 60)
            ("Channel Letters", 10, "WC-01", "Letter vector path & coil program", 1.0, 1.0, 1.0, 2, 0),
            ("Channel Letters", 20, "WC-02", "Laser-cut halo acrylic backs", 1.0, 1.0, 1.0, 2, 0),
            ("Channel Letters", 60, "WC-06", "LED module population & PSU wiring", 1.2, 3.6, 4.0, 2, 0),
            ("Channel Letters", 70, "WC-07", "Halo face sealing & burn-in QA", 1.0, 2.4, 2.6, 2, 0),
            ("Channel Letters", 80, "WC-08", "Template pack & palletize", 0.8, 1.2, 1.4, 2, 0),
            # Digital Totem (SUB-TOT-CHASS feeds seq 60)
            ("Digital Totem", 10, "WC-01", "Enclosure sheet-metal unfold & CAM", 1.5, 2.0, 2.0, 1, 0),
            ("Digital Totem", 60, "WC-06", "55-in LCD, thermal fan & PSU integration", 2.0, 8.0, 8.5, 1, 0),
            ("Digital Totem", 70, "WC-07", "24h optical, water-seal & dielectric QA", 1.5, 5.5, 5.5, 1, 1),
            ("Digital Totem", 80, "WC-08", "Shock-mount vertical crating", 1.0, 2.5, 3.0, 1, 0),
            # Retail Rollout (Direct Make — multi-unit kit allows max_parallel=2 across twin routers/printers)
            ("Retail Rollout", 10, "WC-01", "Colour-profile RIP & imposition", 1.2, 0.25, 0.25, 2, 0),
            ("Retail Rollout", 20, "WC-02", "High-speed flatbed contour routing", 1.5, 0.65, 0.65, 2, 0),
            ("Retail Rollout", 50, "WC-05", "Large-format UV print & roll lamination", 3.0, 1.30, 1.20, 2, 0),
            ("Retail Rollout", 70, "WC-07", "Snap-frame kitting & visual QC", 1.0, 0.55, 0.65, 2, 0),
            ("Retail Rollout", 80, "WC-08", "Store-by-store split pack & label", 0.8, 0.35, 0.45, 2, 0),
            # Wayfinding (SUB-WAY-BLADE feeds seq 50)
            ("Wayfinding", 10, "WC-01", "Sign schedule & tactile braille layout", 1.2, 0.9, 0.9, 2, 0),
            ("Wayfinding", 20, "WC-02", "Directory insert acrylic routing", 0.8, 0.8, 0.8, 2, 0),
            ("Wayfinding", 50, "WC-05", "Direct-to-substrate UV graphics & braille", 2.4, 2.5, 2.4, 2, 0),
            ("Wayfinding", 70, "WC-07", "Blade assembly & hardware check", 1.0, 1.8, 2.0, 2, 0),
            ("Wayfinding", 80, "WC-08", "Floor-by-floor pack & manifest", 0.8, 1.0, 1.2, 2, 0),
        ],
        columns=[
            "product_family", "seq", "wc_id", "operation", "setup_hours",
            "run_hours_per_unit", "labour_hours_per_unit", "max_parallel", "transfer_batch_days",
        ],
    )

    # 8. Per-Day Factory Calendar (exact holidays, PM half-days, and Saturday overtime windows!)
    capacity_calendar = pd.DataFrame(
        [
            (day(5), None, "WC-03", "Overtime_Shift", 0.0, 12.0, "Saturday welding recovery shift window"),
            (day(5), None, "WC-05", "Overtime_Shift", 0.0, 12.0, "Saturday UV print recovery shift window"),
            (day(9), None, "WC-04", "Maintenance", 50.0, 0.0, "Powder booth filter & burner PM (half-day)"),
            (day(12), None, "WC-03", "Overtime_Shift", 0.0, 12.0, "Saturday welding recovery shift window"),
            (day(16), None, "WC-05", "Maintenance", 60.0, 0.0, "UV flatbed printhead calibration & lamp swap"),
            ("2026-12-25", None, "ALL", "Holiday", 0.0, 0.0, "Christmas Day statutory plant holiday"),
            ("2026-12-28", None, "ALL", "Holiday", 0.0, 0.0, "Boxing Day observed statutory holiday"),
            ("2027-01-01", None, "ALL", "Holiday", 0.0, 0.0, "New Year's Day statutory plant holiday"),
        ],
        columns=["date", "week_start", "wc_id", "day_type", "available_pct", "overtime_hours", "reason"],
    )

    # 9. Manual Supervisor Overrides (1 sample inactive override ready to toggle, or add in UI)
    overrides = pd.DataFrame(
        [
            ("OVR-01", "CO-2403", "WC-03", day(1), 1, False, "Example: Pin grocery rebrand channel letters first on Welding", False),
        ],
        columns=["override_id", "order_id", "wc_id", "pinned_date", "priority_rank", "allow_overtime", "note", "active"],
    )

    # 10. Operators & Cross-Training Skills Matrix (28 fictional employees)
    operators_rows = [
        ("OP-01", "Maya Chen", "Day", "WC-01", 34.0, True),
        ("OP-02", "Liam Tremblay", "Day", "WC-01", 32.5, True),
        ("OP-03", "Noah Kowalski", "Day", "WC-02", 35.0, True),
        ("OP-04", "Elena Vasquez", "Day", "WC-02", 34.5, True),
        ("OP-05", "Devon Brooks", "Afternoon", "WC-02", 34.0, True),
        ("OP-06", "Tariq Al-Mansoor", "Afternoon", "WC-02", 33.5, True),
        ("OP-07", "Caleb Morrison", "Day", "WC-03", 38.5, True),
        ("OP-08", "Hana Sato", "Day", "WC-03", 37.5, True),
        ("OP-09", "Marcus Gagnon", "Day", "WC-03", 36.5, True),
        ("OP-10", "Viktor Petrov", "Afternoon", "WC-03", 38.0, True),
        ("OP-11", "Samira Patel", "Afternoon", "WC-03", 36.0, True),
        ("OP-12", "Owen Gallagher", "Day", "WC-04", 33.0, True),
        ("OP-13", "Chloe Moreau", "Day", "WC-04", 32.5, True),
        ("OP-14", "Jordan Osei", "Afternoon", "WC-04", 33.0, True),
        ("OP-15", "Lucas Peltier", "Afternoon", "WC-04", 31.5, True),
        ("OP-16", "Priya Nair", "Day", "WC-05", 35.5, True),
        ("OP-17", "Ethan Bouchard", "Day", "WC-05", 34.5, True),
        ("OP-18", "Nadia Reyes", "Afternoon", "WC-05", 35.0, True),
        ("OP-19", "Gavin Fraser", "Afternoon", "WC-05", 33.5, True),
        ("OP-20", "Aisha Rahman", "Day", "WC-06", 34.0, True),
        ("OP-21", "Daniel Lindqvist", "Day", "WC-06", 33.5, True),
        ("OP-22", "Keiko Tanaka", "Afternoon", "WC-06", 34.0, True),
        ("OP-23", "Mateo Silva", "Day", "WC-07", 32.0, True),
        ("OP-24", "Rachel Mercer", "Day", "WC-07", 32.5, True),
        ("OP-25", "Benito Cruz", "Afternoon", "WC-07", 32.0, True),
        ("OP-26", "Tessa MacLeod", "Day", "WC-08", 30.5, True),
        ("OP-27", "Andre Baptiste", "Day", "WC-08", 30.0, True),
        ("OP-28", "Soren Halvorsen", "Day", "WC-07", 33.0, True),
        ("OP-29", "Kieran Vance", "Afternoon", "WC-02", 33.5, True),
    ]
    operators = pd.DataFrame(
        operators_rows,
        columns=["operator_id", "name", "shift", "home_wc_id", "hourly_wage", "active"],
    )

    cross_skills = {
        ("OP-01", "WC-05"): 3,
        ("OP-03", "WC-03"): 3,
        ("OP-05", "WC-03"): 3,
        ("OP-06", "WC-05"): 3,
        ("OP-09", "WC-02"): 3,
        ("OP-13", "WC-05"): 2,
        ("OP-17", "WC-01"): 3,
        ("OP-21", "WC-07"): 4,
        ("OP-23", "WC-06"): 3,
        ("OP-24", "WC-08"): 3,
        ("OP-25", "WC-06"): 3,
        ("OP-28", "WC-05"): 3,
        ("OP-11", "WC-02"): 2,
        ("OP-15", "WC-03"): 2,
        ("OP-19", "WC-06"): 2,
    }
    skill_rows = []
    wcs = list(work_centers["wc_id"])
    for idx, op in enumerate(operators.itertuples()):
        for w in wcs:
            lvl = (4 if idx % 3 == 0 else 3) if w == op.home_wc_id else cross_skills.get((op.operator_id, w), 0)
            skill_rows.append((op.operator_id, w, lvl))
    skills = pd.DataFrame(skill_rows, columns=["operator_id", "wc_id", "skill_level"])

    # 11. 10-Day Shift Execution Log + Today's Intra-Shift Status
    rng = np.random.default_rng(42)
    work_days = [d0 - timedelta(days=k) for k in range(13, -1, -1) if (d0 - timedelta(days=k)).weekday() < 5][-10:]
    shift_rows = []
    reasons = {
        "WC-02": "CNC vacuum hold-down seal swap",
        "WC-03": "Argon shielding gas manifold changeover",
        "WC-04": "Powder cyclone colour cleanout",
        "WC-05": "UV printhead purge & media skew",
        "WC-06": "Awaiting kitted LED driver harnesses",
    }
    active_orders = ["CO-2401", "CO-2402", "CO-2403", "CO-2404", "CO-2405", "CO-2406"]
    for di, dt in enumerate(work_days):
        is_today = dt == d0
        frac = 0.75 if is_today else 1.0
        for wc in work_centers.itertuples():
            shifts_today = ["Day"] if is_today else (["Day", "Afternoon"] if wc.shifts_per_day >= 2 else ["Day"])
            for sh in shifts_today:
                base_plan = wc.machines * wc.hours_per_shift * (wc.efficiency_pct / 100.0)
                planned = round(base_plan * (frac if (is_today and sh == "Day") else 1.0), 1)
                att_factor = 0.87 if wc.wc_id in ("WC-03", "WC-05") else float(rng.uniform(0.94, 1.03))
                if is_today and wc.wc_id == "WC-03":
                    att_factor = 0.82
                if is_today and wc.wc_id == "WC-05":
                    att_factor = 0.89
                earned = round(planned * att_factor, 1)
                ot = round(2.0 if (not is_today and wc.wc_id in ("WC-03", "WC-05") and di % 2 == 0) else 0.0, 1)
                actual = round(wc.machines * wc.hours_per_shift * (frac if is_today else 1.0) + ot, 1)
                needed = int(wc.min_operators_shift)
                assigned = needed - 1 if (wc.wc_id == "WC-03" and sh == "Afternoon") or (is_today and wc.wc_id == "WC-03") else needed
                d_min = 0.0
                d_rsn = ""
                if wc.wc_id in reasons and (is_today or (di + int(wc.wc_id[-1])) % 3 == 0):
                    d_min = float(35 if (is_today and wc.wc_id == "WC-03") else rng.choice([20, 25, 30, 45]))
                    d_rsn = reasons[wc.wc_id]
                ord_id = active_orders[(di + int(wc.wc_id[-1])) % len(active_orders)]
                shift_rows.append(
                    (dt.isoformat(), sh, wc.wc_id, ord_id, planned, earned, actual, ot, needed, assigned, d_min, d_rsn)
                )
    shift_log = pd.DataFrame(
        shift_rows,
        columns=[
            "date", "shift", "wc_id", "order_id", "planned_hours", "earned_hours",
            "actual_hours", "overtime_hours", "people_needed", "people_assigned", "downtime_min", "downtime_reason",
        ],
    )

    # 12. Today's Hourly Output
    hourly_rows = []
    for wc in work_centers.itertuples():
        hr_plan = round(wc.machines * (wc.efficiency_pct / 100.0), 2)
        for hr in range(6, 12):
            mult = 0.72 if (wc.wc_id == "WC-03" and hr in (8, 9)) else (0.82 if (wc.wc_id == "WC-05" and hr == 10) else 0.98)
            hourly_rows.append((d0.isoformat(), hr, wc.wc_id, hr_plan, round(hr_plan * mult, 2)))
    hourly_output = pd.DataFrame(hourly_rows, columns=["date", "hour", "wc_id", "planned_hours", "earned_hours"])

    # 13. Quality Inspections & CAPA Events
    quality_events = pd.DataFrame(
        [
            ("QE-101", work_days[-8].isoformat(), "WC-03", "CO-2401", 18, 17, "Cabinet corner weld porosity", 2.5, 85.0, "Closed", "Caleb Morrison", "Damp filler rod batch replaced"),
            ("QE-102", work_days[-6].isoformat(), "WC-05", "CO-2404", 35, 34, "Laminate edge silvering", 1.5, 110.0, "Closed", "Priya Nair", "Nip roller pressure recalibrated"),
            ("QE-103", work_days[-4].isoformat(), "WC-04", "CO-2402", 24, 22, "Orange-peel powder texture", 3.5, 160.0, "Root cause", "Owen Gallagher", "Booth ground clamp resistance high"),
            ("QE-104", work_days[-2].isoformat(), "WC-06", "CO-2403", 28, 28, "", 0.0, 0.0, "Closed", "", ""),
            ("QE-105", work_days[-1].isoformat(), "WC-02", "CO-2402", 32, 31, "Acrylic kerf burring", 1.0, 95.0, "Containment", "Noah Kowalski", "Router O-flute bit life limit lowered to 18h"),
            ("QE-106", d0.isoformat(), "WC-05", "CO-2404", 20, 19, "Colour delta > 2.5 dE on Espresso", 1.5, 145.0, "Open", "Priya Nair", "Media lot ICC profile drift after lamp warm-up"),
            ("QE-107", d0.isoformat(), "WC-03", "CO-2401", 12, 11, "Gusset stitch weld undercut", 2.0, 60.0, "Open", "Caleb Morrison", "Temporary jig clamp slip on 200mm extrusion"),
            ("QE-108", d0.isoformat(), "WC-07", "CO-2402", 16, 16, "", 0.0, 0.0, "Closed", "", ""),
        ],
        columns=[
            "event_id", "date", "wc_id", "order_id", "inspected", "passed",
            "defect_type", "rework_hours", "scrap_cost", "capa_status", "capa_owner", "root_cause",
        ],
    )

    # 14. Safety Events
    safety_events = pd.DataFrame(
        [
            ("SF-01", (d0 - timedelta(days=142)).isoformat(), "WC-03", "Day", "Recordable", "Minor wrist sprain handling steel baseplate (last recordable)", "Closed"),
            ("SF-02", work_days[-7].isoformat(), "WC-02", "Afternoon", "Hazard fixed", "Acrylic offcut bin obstructing laser e-stop walkway cleared", "Closed"),
            ("SF-03", work_days[-3].isoformat(), "WC-08", "Day", "Near miss", "Forklift blind-spot near crating bay; convex mirror & floor strobe added", "Closed"),
            ("SF-04", d0.isoformat(), "WC-04", "Day", "Near miss", "Powder booth hook latch worn under heavy cabinet load; tagged out", "Open"),
        ],
        columns=["event_id", "date", "wc_id", "shift", "severity", "description", "status"],
    )

    # 15. ERP Variances & Transaction Hygiene
    erp_variances = pd.DataFrame(
        [
            ("ERP-401", day(-6), "CO-2400A", "WC-08", "Unposted completion", 0.0, 4550.0, "Tessa MacLeod", "Open"),
            ("ERP-402", day(-5), "CO-2401", "WC-03", "Labour variance", 8.5, 697.0, "Caleb Morrison", "Open"),
            ("ERP-403", day(-4), "CO-2402", "WC-04", "Material scrap variance", 0.0, 380.0, "Owen Gallagher", "Open"),
            ("ERP-404", day(-2), "CO-2404", "WC-05", "BOM backflush error", 0.0, 520.0, "Priya Nair", "Open"),
            ("ERP-405", day(-1), "CO-2401", "WC-02", "Missing clock-out", 3.2, 250.0, "Noah Kowalski", "Open"),
        ],
        columns=["tx_id", "created_date", "order_id", "wc_id", "kind", "hours_var", "cost_var", "owner", "status"],
    )

    # 16. Tier 1 / Tier 2 SQDCC Countermeasures
    countermeasures = pd.DataFrame(
        [
            ("CM-01", day(-3), "Delivery", "WC-03", "Welding queue delaying Pylon & Channel orders", "Afternoon shift 1 welder short + unlevelled Week 1-2 jobs", "Cross-assign OP-05 from CNC & defer slack orders", "Production Supervisor", day(2), "In progress"),
            ("CM-02", day(-2), "Quality", "WC-05", "Espresso vinyl dE colour shift on first 2m of roll", "UV lamp warm-up profile mismatch", "Lock 10-min warm-up checklist & batch Espresso jobs together", "Print Lead", day(3), "Open"),
            ("CM-03", day(-1), "Cost", "WC-04", "Repeated colour changeovers burning booth hours", "Jobs released in raw order entry sequence", "Group Midnight Navy & Forest Green jobs into colour campaigns", "Sr. Scheduler", day(1), "In progress"),
            ("CM-04", day(0), "Safety", "WC-04", "Overhead conveyor hook latch wear spotted", "Heavy pylon cabinets exceeding standard hook cycle life", "Replace all 24 hooks with rated swivel shackles before Afternoon shift", "Maintenance Lead", day(1), "Open"),
        ],
        columns=["cm_id", "date", "tier", "wc_id", "issue", "root_cause", "countermeasure", "owner", "due_date", "status"],
    )

    # 17. Rolling Weekly Action Log
    actions = pd.DataFrame(
        [
            ("ACT-01", "Materials", "CO-2405", "Confirm air-freight expedite on PO-8804 (55-in LCD panels) with Solstice Outdoor Displays", "Buyer / Materials", day(1), "Open", "Saves 9 days; avoids $8.5k rail concourse penalty"),
            ("ACT-02", "Schedule", "CO-2411", "Escalate architectural proof sign-off with Redwood Financial project manager", "Customer Service", day(2), "Open", "Unlocks job release gate before Week 2 laser slot"),
            ("ACT-03", "Staffing", "WC-03", "Complete final 12h qualification check for Lucas Peltier (OP-15) on aluminum tack welding", "Welding Lead", day(4), "In progress", "Raises Afternoon shift welding coverage to 3/3"),
            ("ACT-04", "ERP", "CO-2400A", "Post final shipment receipt & clear unbilled job completion ERP-401", "Production Manager", day(1), "Open", "Clears $4,550 aged WIP before month-end"),
        ],
        columns=["action_id", "area", "order_id", "action", "owner", "due_date", "status", "impact_note"],
    )

    core = Dataset(
        settings=s,
        orders=normalize("orders", orders),
        items=normalize("items", items),
        bom=normalize("bom", bom),
        suppliers=normalize("suppliers", suppliers),
        purchase_orders=normalize("purchase_orders", purchase_orders),
        work_centers=normalize("work_centers", work_centers),
        routings=normalize("routings", routings),
        capacity_calendar=normalize("capacity_calendar", capacity_calendar),
        operators=normalize("operators", operators),
        skills=normalize("skills", skills),
        shift_log=normalize("shift_log", shift_log),
        hourly_output=normalize("hourly_output", hourly_output),
        quality_events=normalize("quality_events", quality_events),
        safety_events=normalize("safety_events", safety_events),
        erp_variances=normalize("erp_variances", erp_variances),
        countermeasures=normalize("countermeasures", countermeasures),
        actions=normalize("actions", actions),
        overrides=normalize("overrides", overrides),
    )
    return add_pnl(add_kaizen(add_order_promise_sample(core), "sign"), "sign")
