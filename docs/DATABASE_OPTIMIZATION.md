# Database Optimization

Author: Daulet Tanirberdi

## Goal

The goal was to improve database performance
in the Student Marketplace project.

## Changes

- Checked the database structure and indexes.
- Added 10 candidate database indexes.
- Improved the catalog SQL query using GROUP BY
  and LEFT JOIN.
- Created migration and rollback scripts.
- Added automated database tests.

## Testing

I used a local PostgreSQL database with:

- 10,000 products
- 2,000 purchases
- 1,000 seller reviews

## Performance Results

| Test | Old SQL (ms) | New SQL (ms) |
|---|---:|---:|
| 1 | 8323.516 | 304.998 |
| 2 | 8120.697 | 276.340 |
| 3 | 8150.324 | 273.124 |
| Average | 8198.179 | 284.821 |

The catalog query was about 28.8 times faster
with the same indexes installed.

Both queries returned the same 7,000 records.
No missing or extra records were found.

All 7 database optimization tests passed.

## Limitations

The tests used synthetic local data.
The benefit of every new index was not confirmed.
The full test suite reported 31 errors because
of the local Docker network configuration.
GitHub CI validation is still required.

The production database was not changed.

## Conclusion

The new SQL query reduces repeated calculations
and improves database performance.

The performance tests were performed before removing one loyalty index for migration compatibility.
