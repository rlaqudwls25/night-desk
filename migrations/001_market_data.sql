-- 종목별 일봉 (수정주가). 배당·분할 뒤에는 과거 값 전체가 바뀌므로 종목 단위로 통째로 다시 받아 덮어쓴다.
create table if not exists prices_daily (
    symbol text not null,
    date date not null,
    open numeric(18, 6) not null,
    high numeric(18, 6) not null,
    low numeric(18, 6) not null,
    close numeric(18, 6) not null,
    volume bigint not null,
    fetched_at timestamptz not null default now(),
    primary key (symbol, date)
);

-- 거시 지표 (VIX, 금리 등). series는 FRED 시리즈 ID
create table if not exists macro_daily (
    series text not null,
    date date not null,
    value numeric(18, 6) not null,
    fetched_at timestamptz not null default now(),
    primary key (series, date)
);

-- 공개 키로는 읽히지 않게 한다. 서버는 Postgres 연결 문자열(풀러 주소)로 붙는다.
alter table prices_daily enable row level security;
alter table macro_daily enable row level security;
