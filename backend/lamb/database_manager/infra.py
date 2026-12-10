"""Connections, SQLite settings, maintenance, statistics, table-name checks and the audit log.

Part of LambDatabaseManager (lamb.database_manager); see the package docstring.
"""
import sqlite3
import os
import json
import time
from typing import Optional, Dict, Any
from lamb.logging_config import get_logger

# The logger of lamb.database_manager: records keep the name they had before the split.
logger = get_logger("lamb.database_manager", component="DB")


class InfraMixin:
    def _configure_database_optimizations(self):
        """
        Configure SQLite PRAGMA settings for optimal performance and scalability.
        This should be called once during initialization.
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish connection for optimization")
            return
        
        try:
            cursor = connection.cursor()
            
            # Enable WAL (Write-Ahead Logging) mode for better concurrency
            # WAL allows multiple readers while a write is in progress
            cursor.execute("PRAGMA journal_mode=WAL")
            logger.info("WAL mode enabled")
            
            # Set synchronous to NORMAL for better performance
            # NORMAL is safe with WAL mode and provides good balance
            cursor.execute("PRAGMA synchronous=NORMAL")
            
            # Set page size (must be set before any tables are created, but we can check)
            # 4096 is a good balance for modern systems
            cursor.execute("PRAGMA page_size=4096")
            
            # Set cache size to 10MB (-10000 pages = ~40MB with 4KB pages)
            # Negative value means KB, positive means pages
            cursor.execute("PRAGMA cache_size=-10000")
            
            # Enable memory-mapped I/O for better performance (256MB)
            cursor.execute("PRAGMA mmap_size=268435456")
            
            # Set temp store to memory for faster temporary operations
            cursor.execute("PRAGMA temp_store=MEMORY")
            
            # Enable automatic indexing for optimization
            cursor.execute("PRAGMA automatic_index=ON")
            
            # Set busy timeout to 5 seconds to handle concurrent access
            cursor.execute("PRAGMA busy_timeout=5000")
            
            connection.commit()
            
            # Log current settings for verification
            cursor.execute("PRAGMA journal_mode")
            journal_mode = cursor.fetchone()[0]
            
            cursor.execute("PRAGMA synchronous")
            sync_mode = cursor.fetchone()[0]
            
            cursor.execute("PRAGMA cache_size")
            cache_size = cursor.fetchone()[0]
            
            logger.info(f"Database optimizations applied - Journal: {journal_mode}, Sync: {sync_mode}, Cache: {cache_size}")
            
        except sqlite3.Error as e:
            logger.error(f"Error configuring database optimizations: {e}")
        finally:
            connection.close()

    def get_connection(self):
        """
        Get a database connection with per-connection optimizations.
        """
        try:
            connection = sqlite3.connect(self.db_path, timeout=10.0)
            
            # Per-connection optimizations
            cursor = connection.cursor()
            
            # Set busy timeout for this connection (5 seconds)
            cursor.execute("PRAGMA busy_timeout=5000")
            
            # Enable foreign keys for referential integrity
            cursor.execute("PRAGMA foreign_keys=ON")
            
            return connection
        except sqlite3.Error as e:
            logger.error(f"Failed to connect to database: {e}")
            return None

    def optimize_database(self, vacuum: bool = True):
        """
        Perform database optimization operations.

        Args:
            vacuum (bool): If True perform VACUUM (costly). If False run only ANALYZE and PRAGMA optimize.

        Should be called periodically (e.g., during maintenance windows).
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish connection for optimization")
            return False
        
        try:
            cursor = connection.cursor()
            
            # Analyze the database to update statistics for query optimization
            logger.info("Running ANALYZE on database...")
            cursor.execute("ANALYZE")
            
            # VACUUM is optional because it's expensive; perform only when requested
            if vacuum:
                # Ensure WAL is checkpointed before VACUUM
                logger.info("Checkpointing WAL before VACUUM...")
                try:
                    self.checkpoint_wal()
                except Exception as e:
                    logger.warning(f"Failed to checkpoint WAL before VACUUM: {e}")

                # Vacuum the database to reclaim space and defragment
                # Note: VACUUM requires exclusive access and can take time
                logger.info("Running VACUUM on database...")
                cursor.execute("VACUUM")
            else:
                logger.info("Skipping VACUUM (scheduled optimize without vacuum)")
            
            # Optimize the database
            cursor.execute("PRAGMA optimize")
            
            connection.commit()
            logger.info("Database optimization completed successfully (vacuum=%s)" % vacuum)
            return True
            
        except sqlite3.Error as e:
            logger.error(f"Error during database optimization: {e}")
            return False
        finally:
            connection.close()

    def checkpoint_wal(self):
        """
        Checkpoint the WAL file to move data into the main database.
        This is useful for periodic maintenance.
        """
        connection = self.get_connection()
        if not connection:
            logger.error("Could not establish connection for WAL checkpoint")
            return False
        
        try:
            cursor = connection.cursor()
            
            # Perform WAL checkpoint
            cursor.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            result = cursor.fetchone()
            
            logger.info(f"WAL checkpoint completed: {result}")
            return True
            
        except sqlite3.Error as e:
            logger.error(f"Error during WAL checkpoint: {e}")
            return False
        finally:
            connection.close()

    def get_database_stats(self):
        """
        Get database statistics for monitoring.
        """
        connection = self.get_connection()
        if not connection:
            return {}
        
        try:
            cursor = connection.cursor()
            stats = {}
            
            # Get database size
            cursor.execute("PRAGMA page_count")
            page_count = cursor.fetchone()[0]
            cursor.execute("PRAGMA page_size")
            page_size = cursor.fetchone()[0]
            stats['database_size_mb'] = (page_count * page_size) / (1024 * 1024)
            
            # Get WAL file size
            cursor.execute("PRAGMA journal_mode")
            journal_mode = cursor.fetchone()[0]
            stats['journal_mode'] = journal_mode
            
            if journal_mode == 'wal':
                wal_path = self.db_path + '-wal'
                if os.path.exists(wal_path):
                    stats['wal_size_mb'] = os.path.getsize(wal_path) / (1024 * 1024)
            
            # Get table counts
            cursor.execute(f"""
                SELECT COUNT(*) FROM {self.table_prefix}Creator_users
            """)
            stats['user_count'] = cursor.fetchone()[0]
            
            cursor.execute(f"""
                SELECT COUNT(*) FROM {self.table_prefix}assistants
            """)
            stats['assistant_count'] = cursor.fetchone()[0]
            
            cursor.execute(f"""
                SELECT COUNT(*) FROM {self.table_prefix}organizations
            """)
            stats['organization_count'] = cursor.fetchone()[0]
            
            return stats
            
        except sqlite3.Error as e:
            logger.error(f"Error getting database stats: {e}")
            return {}
        finally:
            connection.close()

    def _validate_table_name(self, table_name: str) -> str:
        """Validate table name to prevent SQL injection"""
        if not table_name.isalnum() and not all(c in '_' for c in table_name if not c.isalnum()):
            raise ValueError(f"Invalid table name: {table_name}")
        return table_name

    def _get_table_name(self, base_name: str) -> str:
        """Get full table name with prefix"""
        return self._validate_table_name(f"{self.table_prefix}{base_name}")

    def write_audit_log(self, organization_id: int, actor_user_id: int,
                        action: str, target_type: str, target_id: str,
                        details: Dict[str, Any] = None) -> Optional[int]:
        """Write an entry to the audit log.

        Args:
            organization_id: Organization ID.
            actor_user_id: User who performed the action.
            action: Action string (e.g. 'library.create').
            target_type: Target type ('library' or 'library_item').
            target_id: Target UUID.
            details: Optional details dict.

        Returns:
            Audit log entry ID, or None on failure.
        """
        connection = self.get_connection()
        if not connection:
            return None
        try:
            with connection:
                cursor = connection.cursor()
                now = int(time.time())
                cursor.execute(f"""
                    INSERT INTO {self.table_prefix}audit_log
                    (organization_id, actor_user_id, action, target_type, target_id, details, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (organization_id, actor_user_id, action, target_type, target_id,
                      json.dumps(details or {}), now))
                return cursor.lastrowid
        except sqlite3.Error as e:
            logger.error(f"Database error writing audit log: {e}")
            return None
        finally:
            connection.close()
