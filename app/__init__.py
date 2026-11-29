import logging

# httpx는 요청 주소를 INFO로 남기는데, FRED는 주소에 키가 들어간다.
logging.getLogger("httpx").setLevel(logging.WARNING)
