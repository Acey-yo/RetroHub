"""Start: python -m retrohub [--host 0.0.0.0] [--port 8787]"""
import argparse
import logging

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="retrohub")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run("retrohub.api:app", host=args.host, port=args.port, log_level=args.log_level,
                proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
