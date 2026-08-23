// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/MakarCoin.sol";

contract MakarCoinTest {
    MakarCoin coin;
    address alice = address(0xA11CE);
    address bob = address(0xB0B);

    function setUp() public {
        coin = new MakarCoin("MakarCoin", "MKR");
    }

    function test_InitialSupply() public view {
        require(coin.balanceOf(address(this)) == 1_000_000 * 10 ** 18, "Deployer should have 1M MKR");
        require(coin.totalSupply() == 1_000_000 * 10 ** 18, "Total supply should match initial mint");
    }

    function test_FaucetMint() public {
        uint256 mintAmount = 1000 * 10 ** 18;
        coin.mint(alice, mintAmount);
        require(coin.balanceOf(alice) == mintAmount, "Alice should have minted balance");
        require(coin.totalSupply() == (1_000_000 + 1000) * 10 ** 18, "Total supply should increase");
    }

    function test_TransferAndAllowance() public {
        coin.mint(alice, 500 * 10 ** 18);
        
        // Transfer from deployer
        coin.transfer(bob, 100 * 10 ** 18);
        require(coin.balanceOf(bob) == 100 * 10 ** 18, "Bob should receive transfer");

        // Approval
        coin.approve(bob, 200 * 10 ** 18);
        require(coin.allowance(address(this), bob) == 200 * 10 ** 18, "Bob allowance set");
    }
}
