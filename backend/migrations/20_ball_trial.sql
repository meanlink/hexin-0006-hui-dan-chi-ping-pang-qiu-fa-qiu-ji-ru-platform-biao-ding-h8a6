CREATE TABLE IF NOT EXISTS trial_sessions (
    code VARCHAR(20) PRIMARY KEY,
    zone_code VARCHAR(15) NOT NULL,
    training_group VARCHAR(50) NOT NULL,
    candidate_code VARCHAR(20) NOT NULL,
    baseline_code VARCHAR(20) NOT NULL,
    status VARCHAR(12) NOT NULL DEFAULT 'open' CHECK (status IN ('open','switched','voided')),
    opened_by VARCHAR(150) NOT NULL,
    opened_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    switched_at TIMESTAMP NULL,
    FOREIGN KEY (zone_code) REFERENCES court_zones(code),
    FOREIGN KEY (candidate_code) REFERENCES dial_profiles(code),
    FOREIGN KEY (baseline_code) REFERENCES dial_profiles(code)
);

CREATE TABLE IF NOT EXISTS trial_ballshots (
    code VARCHAR(24) PRIMARY KEY,
    session_code VARCHAR(20) NOT NULL,
    round_no TINYINT NOT NULL CHECK (round_no BETWEEN 1 AND 6),
    side VARCHAR(10) NOT NULL CHECK (side IN ('candidate','baseline')),
    observed_x DOUBLE NOT NULL CHECK (observed_x BETWEEN -20 AND 170),
    observed_y DOUBLE NOT NULL CHECK (observed_y BETWEEN -100 AND 100),
    recorded_by VARCHAR(150) NOT NULL,
    recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_trial_round_side (session_code, round_no, side),
    FOREIGN KEY (session_code) REFERENCES trial_sessions(code)
);
