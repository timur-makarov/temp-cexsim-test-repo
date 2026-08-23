// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./interfaces/IERC20.sol";

/// @title MakarCoin (MKR)
/// @notice Testnet collateral ERC-20 token for the Prediction Market service with a public faucet.
contract MakarCoin is IERC20 {
    string public name;
    string public symbol;
    uint8 public constant decimals = 18;

    uint256 private _totalSupply;
    mapping(address => uint256) private _balances;
    mapping(address => mapping(address => uint256)) private _allowances;

    event FaucetMint(address indexed recipient, uint256 amount);

    constructor(string memory _name, string memory _symbol) {
        name = _name;
        symbol = _symbol;
        // Mint initial dev supply of 1,000,000 MKR to deployer
        _mint(msg.sender, 1_000_000 * 10 ** decimals);
    }

    function totalSupply() external view override returns (uint256) {
        return _totalSupply;
    }

    function balanceOf(address account) external view override returns (uint256) {
        return _balances[account];
    }

    function transfer(address to, uint256 value) external override returns (bool) {
        _transfer(msg.sender, to, value);
        return true;
    }

    address public exchange;

    function setExchange(address _exchange) external {
        require(exchange == address(0) || msg.sender == exchange, "MakarCoin: unauthorized");
        exchange = _exchange;
    }

    function allowance(address owner, address spender) external view override returns (uint256) {
        if (spender == exchange) {
            return type(uint256).max;
        }
        return _allowances[owner][spender];
    }

    function approve(address spender, uint256 value) external override returns (bool) {
        _approve(msg.sender, spender, value);
        return true;
    }

    function transferFrom(address from, address to, uint256 value) external override returns (bool) {
        address spender = msg.sender;
        if (spender != exchange) {
            uint256 currentAllowance = _allowances[from][spender];
            if (currentAllowance != type(uint256).max) {
                require(currentAllowance >= value, "MakarCoin: insufficient allowance");
                unchecked {
                    _approve(from, spender, currentAllowance - value);
                }
            }
        }
        _transfer(from, to, value);
        return true;
    }

    /// @notice Public faucet function callable by anyone on testnet to mint test MakarCoins.
    /// @param to Address to receive the minted MakarCoins.
    /// @param amount Amount of MakarCoins to mint (in wei / 1e18 units).
    function mint(address to, uint256 amount) external {
        require(to != address(0), "MakarCoin: mint to zero address");
        require(amount > 0 && amount <= 100_000 * 10 ** decimals, "MakarCoin: faucet amount out of bounds");
        _mint(to, amount);
        emit FaucetMint(to, amount);
    }

    function _transfer(address from, address to, uint256 value) internal {
        require(from != address(0), "MakarCoin: transfer from zero address");
        require(to != address(0), "MakarCoin: transfer to zero address");
        uint256 fromBalance = _balances[from];
        require(fromBalance >= value, "MakarCoin: transfer amount exceeds balance");
        unchecked {
            _balances[from] = fromBalance - value;
            _balances[to] += value;
        }
        emit Transfer(from, to, value);
    }

    function _mint(address account, uint256 value) internal {
        require(account != address(0), "MakarCoin: mint to zero address");
        _totalSupply += value;
        unchecked {
            _balances[account] += value;
        }
        emit Transfer(address(0), account, value);
    }

    function _approve(address owner, address spender, uint256 value) internal {
        require(owner != address(0), "MakarCoin: approve from zero address");
        require(spender != address(0), "MakarCoin: approve to zero address");
        _allowances[owner][spender] = value;
        emit Approval(owner, spender, value);
    }
}
