# Multi-item Orders, Promo Coupons, Price Offers & Looking For Board

## Overview

This feature set extends Student Marketplace with complete end-to-end marketplace workflows:

1. **Multi-item Cart Checkout & Order Tracking (`backend/orders.py`)**
   - Checkout all available items in the cart in a single atomic transaction (`orders` + `order_items`).
   - Supports both authenticated students and guest demo buyers.
   - Campus pickup location selection (`Main Campus Atrium`, `Student Dormitory #1`, `Library Entrance`, `Engineering Building Lobby`).
   - Item-level fulfillment tracking (`Pending` -> `Ready for Pickup` -> `Completed`) for sellers.
   - Buyer order cancellation while `Pending` (`cancel_order`), restoring products back to `Available`.
   - Direct "Message seller" integration with `/messenger/start`.

2. **Student Promo Coupons (`backend/coupons.py`)**
   - Seeded coupons: `STUDENT10` (10% off min 1000 KZT), `CAMPUS500` (500 KZT off min 2000 KZT), `WELCOME15` (15% off min 3000 KZT).
   - Server-side validation of expiry, active status, and minimum order subtotal.

3. **Price Bargaining / Offers (`backend/offers.py`)**
   - Buyers can propose a custom price on any available item (`/items/<id>/offer`).
   - Sellers review incoming offers in `/offers` (`Accept` / `Decline`).
   - Accepted offer prices are automatically applied in the cart (`backend/cart.py`) and checkout (`backend/payments.py` and `backend/orders.py`).

4. **Looking For Board (`backend/requests_board.py`)**
   - Students can post wanted-item requests with a category and max budget (`/requests`).
   - Filterable by search keyword, category, and status (`Open`, `Fulfilled`, `Closed`).
   - Sellers can reply and link one of their active listings directly.

5. **Database & Performance (`backend/migrations/014_orders_offers_coupons_requests.sql`, `backend/database.py`, `backend/app.py`)**
   - `ThreadedConnectionPool` (1–4 connections) preserving `LOYALTY_DEMO_MODE` loopback checks.
   - Additional query indexes complementing `013_database_optimization.sql` + full rollback in `backend/rollbacks/014_orders_offers_coupons_requests.sql`.
   - Catalog price range filters (`min_price`, `max_price`), sorting (`newest`, `price_asc`, `price_desc`), `LATERAL` joins, and short TTL in-process caching.
   - Full `EN / RU / KK` localisation in `backend/locales/`.
