"""Bounded Firecrawl v2 admission and per-request recovery for the pinned SDK.

The client is private to one plugin invocation. This adapter lets the SDK keep
its v2 payload, validation and pagination without retrying an ambiguous POST.
"""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import os
import random
from threading import BoundedSemaphore
import time

import requests


def _parallelism():
    try:
        value = int(os.getenv('FIRECRAWL_MAX_CONCURRENT_CRAWLS','2'))
    except ValueError:
        value = 2
    return max(1,min(64,value))


SLOTS = BoundedSemaphore(_parallelism())
MAX_ATTEMPTS = 5
POLL_SECONDS = 2.0
RETRYABLE_READ = {408,429,500,502,503,504}


class CrawlFailure(ValueError):
    """Only these local messages may be exposed to a user or a job log."""


def deadline(timeout):
    seconds = float(300 if timeout is None else timeout)
    if not math.isfinite(seconds) or seconds <= 0:
        raise CrawlFailure('Use a positive number of seconds for the crawl timeout.')
    return time.monotonic() + min(seconds,86400)


def _remaining(end):
    left = end - time.monotonic()
    if left <= 0:
        raise CrawlFailure('Crawler timed out. Check the existing job before submitting it again.')
    return left


def _wait(seconds,end):
    if seconds >= _remaining(end):
        raise CrawlFailure('Crawler needs more time than the remaining timeout. Check its job status before retrying.')
    time.sleep(seconds)


def retry_delay(value,attempt):
    if value:
        try:
            delay = float(value)
        except (ValueError,TypeError):
            try:
                delay = (parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds()
            except (TypeError,ValueError,OverflowError):
                delay = 0
        if math.isfinite(delay) and delay > 0:
            return delay
    return min(8.0,0.5*(2**attempt)) + random.uniform(0,0.25)


class _Transport:
    def __init__(self, base, end, progress):
        self.base = base
        self.end = end
        self.progress = progress

    def get(self, endpoint, **kwargs):
        return self._request(False,endpoint,**kwargs)

    def post(self, endpoint, data, **kwargs):
        return self._request(True,endpoint,data=data,**kwargs)

    def _request(self, starting, endpoint, **kwargs):
        request = self.base.post if starting else self.base.get
        for attempt in range(MAX_ATTEMPTS):
            # firecrawl-py 4.8 retries POST on 502 and connection loss. An
            # acknowledgement may have gone missing after the job was accepted.
            kwargs.update(retries=1,timeout=min(30.0,_remaining(self.end)))
            retry_after = None
            try:
                response = request(endpoint,**kwargs)
            except (requests.Timeout,requests.ConnectionError):
                if starting:
                    raise CrawlFailure('Crawler submission could not be confirmed. Check the crawler before retrying.') from None
                status = None
            else:
                status = response.status_code
                if 200 <= status < 300:
                    return response
                retry_after = response.headers.get('Retry-After')
                if status in {401,402,403}:
                    raise CrawlFailure(f'Crawler refused access (HTTP {status}). Check service credentials, plan and URL permissions.')
                if starting and status != 429:
                    if status >= 500 or status == 408:
                        raise CrawlFailure(f'Crawler submission was inconclusive (HTTP {status}). Check the crawler before retrying.')
                    raise CrawlFailure(f'Crawler rejected the request (HTTP {status}). Check the URL and crawl settings.')
                if not starting and status not in RETRYABLE_READ:
                    raise CrawlFailure(f'Could not read the submitted crawl (HTTP {status}). Check it before retrying.')
            if attempt+1 == MAX_ATTEMPTS:
                if status == 429:
                    raise CrawlFailure('Crawler rate limit reached (HTTP 429). Wait for capacity and check any submitted job.')
                raise CrawlFailure('Could not read the submitted job after several attempts. Check the crawler before retrying.')
            self.progress('Crawler busy. Waiting for capacity.' if starting else 'Retrying the existing crawl status.')
            _wait(retry_delay(retry_after,attempt),self.end)


def crawl(client,url,options,end,progress):
    if not SLOTS.acquire(timeout=_remaining(end)):
        raise CrawlFailure('Crawl queue timed out before submission. Try again when capacity is available.')
    try:
        transport = client.http_client
        client.http_client = _Transport(transport,end,progress)
        try:
            start = client.start_crawl(url,**options)
            if not start.id:
                raise CrawlFailure('The crawler returned no job ID. Check it before retrying.')
            while True:
                job = client.get_crawl_status(start.id,request_timeout=_remaining(end))
                if job.status == 'completed':
                    return job.data
                if job.status in {'failed','cancelled'}:
                    raise CrawlFailure(f'The crawler marked this job {job.status}. Check the URL and crawler diagnostics.')
                if job.status not in {'scraping','queued','pending','processing'}:
                    raise CrawlFailure('The crawler returned an unknown job state. Check its status before retrying.')
                _wait(POLL_SECONDS,end)
        except CrawlFailure:
            raise
        except Exception:
            raise CrawlFailure('The crawler response could not be verified. Check its job history before retrying.') from None
        finally:
            client.http_client = transport
    finally:
        SLOTS.release()
